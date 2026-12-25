"""AssessmentService: the stateful facade over Postgres that the REST API and agent tools call (decision D33).

Data: the skill catalogue, the grounding chunks and the question bank are read from the shared database (db.py)
on first use and re-read when their source tables change; the student is the shared student record; the engine's
own state (engine state, sessions, attempts, items, jobs) is in the ``assessment`` schema (store.py).

Deterministic operations (priors, blueprints, sessions, grading of keyed items, signals) are
synchronous and need no LLM. LLM work (writing and checking questions, writer.py) runs as a background
job because it takes minutes; open answers are judged synchronously by the LLM judge.

Every mutating call takes the student's lock, so concurrent agents cannot interleave updates to one
student's engine state or session.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from . import catalog as CAT
from . import config as C
from . import db as DB
from .blueprint import Cell, build_blueprint, difficulty_band
from .config import LLMSettings
from .engine import (WARMUP_DELTA_THETA_STOP, WARMUP_SE_CUTOFF, Engine, engine_from_dict, engine_to_dict)
from .grading import GradingError, grade, judge_answer
from .knowledge_base import KnowledgeBase
from .llm_client import LLMClient
from .profile import StudentProfile, from_record
from .prompts import JUDGE_PROMPT_VERSION, PROMPT_VERSION_FULL
from .question_bank import QuestionBank
from .schemas import Item, sample_tests, student_view
from .signals import expected_score, wheel_spin
from .store import AssessmentStore, safe_id
from .taxonomy import ASSESSMENT_TYPES, BLOOM, FORMATS, TARGET_TO_BAND
from .topic_planner import TopicPlanner

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent
RELOAD_CHECK_S = 5.0  # how often the source tables are checked for changes (a cheap count / version query)
SOURCE_TABLES = ("kb.skill", "kb.topic", "kb.goal_profile", "kb.course", "kb.catalogue_course",
                 "kb.catalogue_prereq", "kb.course_skill", "kb.course_skill_mapping", "kb.workbook_goal",
                 "kb.workbook_topic", "kb.topic_skill_mapping", "kb.noncourse_skill", "kb.placement_role_track",
                 "kb.placement_track_skill")
SERVE_RULES = ("adaptive", "until_gate", "fixed")
DEFAULT_SERVE = {"warmup": "adaptive", "check_level": "adaptive", "review": "fixed", "practice": "until_gate",
                 "quiz": "fixed",
                 "checkpoint": "fixed", "goal_mastery": "fixed"}


class ServiceError(ValueError):
    """A request the service refuses (bad argument, wrong state). Carries a machine-readable code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


_CLOCK: "Optional[Any]" = None  # set by AssessmentService(clock=...): the host's clock (simulations, tests)


def _now() -> str:
    import demo_clock  # DEMO_TODAY: the demo's date
    t = _CLOCK() if _CLOCK is not None else demo_clock.now().astimezone()
    return t.isoformat(timespec="seconds")


# student ids whose quiz scope is being computed, per thread (see AssessmentService._quiz_skills)
_SCOPE_BUSY = threading.local()


class AssessmentService:
    def __init__(self, store: Optional[AssessmentStore] = None, settings: Optional[LLMSettings] = None,
                 conninfo: Optional[str] = None, max_jobs: int = 2, clock: Optional[Any] = None):
        """``conninfo``: the shared database (default: the store's, else DATABASE_URL). Nothing is read until the
        first call that needs the catalogue, so building the service is cheap.
        clock: a callable returning an aware datetime; session
        and job timestamps use it (default wall time)."""
        global _CLOCK
        if clock is not None:
            _CLOCK = clock
        self.store = store or AssessmentStore(conninfo)
        self.settings = settings or LLMSettings()
        self._data: Optional[DB.Loaded] = None
        self._fp: Optional[tuple] = None
        self._fp_checked = 0.0
        self._data_lock = threading.RLock()
        self._rec: Any = None
        # student id -> the recommender's ordered quiz scope (RecommendationService.quiz_skills, D130). The gateway
        # sets it; unset (assessment run alone), the scope falls back to the goals' requirements.
        self.skill_source: Optional[Callable[[str], list[str]]] = None
        self._llm: Optional[LLMClient] = None
        self._vllm: Optional[LLMClient] = None
        self._llm_lock = threading.Lock()
        self._jobs = ThreadPoolExecutor(max_workers=max_jobs, thread_name_prefix="assess-job")

    # ------------------------------------------------------------------ data from the shared database (lazy)
    @property
    def conninfo(self) -> str:
        return self.store.conninfo

    def rec_store(self) -> Any:
        """The recommender's store over the same database: the engine KB and the shared student record."""
        if self._rec is None:
            from recommendation_system.src.pg_store import PgStore

            self._rec = PgStore(self.conninfo)
        return self._rec

    def _fingerprint(self) -> tuple:
        c = self.store.conn()
        parts = []
        for t in SOURCE_TABLES:
            if c.execute("SELECT to_regclass(%s) AS t", (t,)).fetchone()["t"] is not None:
                parts.append(f"(SELECT count(*) || ':' || coalesce(sum(version), 0) || ':' || count(invalid_at) "
                             f"FROM {t})")
        row = c.execute("SELECT " + ", ".join(f"{q} AS p{i}" for i, q in enumerate(parts))).fetchone()
        return tuple(row.values())

    def data(self) -> DB.Loaded:
        """Catalogue + chunks, loaded on first use and reloaded when a source table changed (an admin or Adminer
        edit, an ingest): checked at most every RELOAD_CHECK_S seconds."""
        with self._data_lock:
            now = time.monotonic()
            if self._data is not None and now - self._fp_checked < RELOAD_CHECK_S:
                CAT.install(self._data.catalog)
                return self._data
            fp = self._fingerprint()
            self._fp_checked = now
            if self._data is None or fp != self._fp:
                self._data = DB.load(self.conninfo, self.rec_store())
                self._fp = fp
            CAT.install(self._data.catalog)
            return self._data

    @property
    def kb(self) -> KnowledgeBase:
        return self.data().kb

    @property
    def catalog(self) -> CAT.Catalog:
        return self.data().catalog

    @property
    def question_bank(self) -> "QuestionBank":
        """The department question bank (kb.source_question), loaded once per data version: exemplars for
        generation. An absent table is an empty bank (then no question is written)."""
        d = self.data()
        with self._data_lock:
            if getattr(self, "_bank", None) is None or getattr(self, "_bank_fp", None) is not d:
                self._bank = QuestionBank.from_db(self.store.conn())
                self._bank_fp = d
            return self._bank

    # ------------------------------------------------------------------ LLM clients (lazy)
    def llm(self) -> LLMClient:
        with self._llm_lock:
            if self._llm is None:
                self._llm = LLMClient(self.settings)
            return self._llm

    def validator_llm(self) -> LLMClient:
        with self._llm_lock:
            if self._vllm is None:
                vs = self.settings.for_validation()
                self._vllm = self._llm if (vs is self.settings and self._llm) else LLMClient(vs)
            return self._vllm

    # ------------------------------------------------------------------ students
    def _quiz_skills(self, student_id: str) -> Optional[list[str]]:
        """The recommender's quiz scope; None when no source is wired or it cannot answer (the profile then
        falls back to the goals' requirements, so a quiz never fails on it)."""
        if self.skill_source is None:
            return None
        # The recommender's answer reads the student's mastery, which reads this engine's signals, which build this
        # profile again: inside that loop the scope is not needed (signals do not depend on it), so the inner call
        # gets the goals' fallback instead of recursing until the process dies (D130).
        busy = _SCOPE_BUSY.__dict__.setdefault("ids", set())
        if student_id in busy:
            return None
        busy.add(student_id)
        try:
            return list(self.skill_source(student_id))
        except Exception as e:  # noqa: BLE001
            log.warning("quiz scope from the recommender unavailable for %s: %s", student_id, e)
            return None
        finally:
            busy.discard(student_id)

    def _profile(self, student_id: str) -> StudentProfile:
        self.data()  # installs the catalogue the profile reads
        sid = safe_id(student_id, "student_id")
        rec = DB.load_student(self.rec_store(), sid, self._quiz_skills(sid))
        if rec is None:
            raise FileNotFoundError(f"student {student_id!r} is not in the shared student record")
        return from_record(rec)

    def _engine(self, student_id: str) -> tuple[StudentProfile, Engine]:
        p = self._profile(student_id)
        state = self.store.load_engine_state(student_id)
        return p, (engine_from_dict(p, state) if state else Engine.from_profile(p))

    def register_student(self, student_id: str, profile: Optional[dict[str, Any]] = None, overwrite: bool = False
                         ) -> dict[str, Any]:
        """Start the engine state of a student of the shared record (programme, goals, mastery and grades come
        from there; onboarding writes them). ``profile`` is no longer read: survey answers reach the engine through
        the recommender's mastery (D33). ``overwrite`` restarts the engine state from the priors."""
        safe_id(student_id, "student_id")
        if not self.store.in_shared_record(student_id):
            raise ServiceError("NOT_FOUND", f"student {student_id!r} is not in the shared student record; add the "
                                            "student (onboarding or the admin panel) first")
        with self.store.lock(student_id):
            if self.store.student_exists(student_id) and not overwrite:
                raise ServiceError("ALREADY_EXISTS", f"student {student_id!r} already has engine state; pass "
                                                     "overwrite=true to restart it from the priors")
            p = self._profile(student_id)
            from .engine import Engine

            self.store.save_engine_state(student_id, engine_to_dict(Engine.from_profile(p)))
        return {"student_id": student_id, "summary": p.summary(), "priors": self._priors(p),
                "profile_ignored": bool(profile),
                "note": "skills, goals and priors come from the shared student record"}

    @staticmethod
    def _priors(p: StudentProfile) -> dict[str, Any]:
        return {s: {"name": CAT.get().name(s), "p_l0": round(pr.p_l0, 3), "n0": round(pr.n0, 2),
                    "target_level": p.target_for(s),
                    "sources": [{"layer": x["layer"], "x": round(x["x"], 3), "n": round(x["n"], 2)}
                                for x in pr.sources]} for s, pr in p.priors.items()}

    def get_student(self, student_id: str) -> dict[str, Any]:
        p = self._profile(student_id)
        return {"student_id": student_id, "summary": p.summary(), "priors": self._priors(p),
                "gaps": {g: p.gap(g) for g in p.goals}, "registered": self.store.student_exists(student_id),
                "sessions": self.store.list_sessions(student_id)}

    def get_signals(self, student_id: str, now: Optional[str] = None) -> dict[str, Any]:
        p, eng = self._engine(student_id)
        return {"student_id": student_id, "as_of": now or _now(),
                "skills": eng.snapshot(now or _now()), "layer_error_rate": eng.layer_error_rate(),
                "goal_readiness": {g: eng.goal_readiness(g) for g in (p.goals or [])},
                "goals": p.goals}

    # ------------------------------------------------------------------ evidence from other engines (D52)
    def record_external_evidence(self, student_id: str, source: str, items: list[dict[str, Any]],
                                 now: Optional[str] = None) -> dict[str, Any]:
        """Apply evidence another engine produced (a teach-back session) to this student's mastery.

        items: [{evidence_id, skill_id, y (0-1), w (0-1), bloom_level? (1-6, default 3), observed_at?, detail?}]

        Every item is validated before anything is written (an unknown skill or a bad number fails the whole call).
        An evidence_id already applied for this source is returned as ``duplicate`` and changes nothing, so a retry
        is safe. A student of the shared record with no engine state yet gets one from the priors, as on a first
        quiz. The new rows and the engine state are written in one transaction. Returns P(L) before and after per
        applied item."""
        safe_id(student_id, "student_id")
        if not isinstance(source, str) or not source.replace("_", "").isalpha() or source != source.lower():
            raise ServiceError("INVALID_REQUEST", "source must be a lower-case word such as 'teachback'")
        items = list(items or [])
        if not items:
            raise ServiceError("INVALID_REQUEST", "items is empty")
        self.data()  # installs the catalogue
        cat = CAT.get()
        clean, seen = [], set()
        for i, it in enumerate(items):
            eid, skill = str(it.get("evidence_id") or "").strip(), it.get("skill_id")
            if not eid:
                raise ServiceError("INVALID_REQUEST", f"items[{i}]: evidence_id is required")
            if eid in seen:
                raise ServiceError("INVALID_REQUEST", f"items[{i}]: evidence_id {eid!r} appears twice")
            seen.add(eid)
            if not cat.has(skill):
                raise ServiceError("UNKNOWN_SKILL", f"items[{i}]: skill {skill!r} is not in the assessment "
                                                    "catalogue (sk_* / nc_* / cs_*)")
            try:
                y, w, bloom = float(it["y"]), float(it["w"]), int(it.get("bloom_level") or 3)
            except (KeyError, TypeError, ValueError) as e:
                raise ServiceError("INVALID_REQUEST", f"items[{i}]: y and w must be numbers ({e})") from e
            if not (0 <= y <= 1 and 0 <= w <= 1 and 1 <= bloom <= 6):
                raise ServiceError("INVALID_REQUEST", f"items[{i}]: need 0 <= y <= 1, 0 <= w <= 1, 1 <= bloom_level"
                                                      f" <= 6 (got y={y}, w={w}, bloom_level={bloom})")
            misc = [str(m) for m in (it.get("misconceptions") or []) if str(m).strip()]
            clean.append({"evidence_id": eid, "skill_id": skill, "y": y, "w": w, "bloom_level": bloom,
                          "observed_at": it.get("observed_at") or now or _now(),
                          "detail": {**(it.get("detail") or {}), **({"misconceptions": misc} if misc else {})},
                          "misconceptions": misc})
        applied, duplicate = [], []
        with self.store.lock(student_id):
            p, eng = self._engine(student_id)  # NOT_FOUND for a student the shared record lacks
            done = self.store.external_evidence(source, [c["evidence_id"] for c in clean])
            todo = [c for c in clean if c["evidence_id"] not in done]
            duplicate = [{"evidence_id": e, "skill_id": r["skill_id"], "p_before": r["p_before"],
                          "p_after": r["p_after"]} for e, r in done.items()]
            if todo:
                rows = []
                for c in todo:
                    up = eng.apply_external(c["skill_id"], c["y"], c["w"], c["bloom_level"], c["observed_at"],
                                            c["misconceptions"])
                    rows.append({**{k: v for k, v in c.items() if k != "misconceptions"}, "source": source,
                                 "student_id": student_id,
                                 "p_before": up["P(L)"][0], "p_after": up["P(L)"][1],
                                 "theta_before": up["theta"][0], "theta_after": up["theta"][1]})
                    applied.append({"evidence_id": c["evidence_id"], "skill_id": c["skill_id"],
                                    "p_before": up["P(L)"][0], "p_after": up["P(L)"][1], "update": up})
                with self.store.conn().transaction():
                    for r in rows:
                        self.store.insert_external_evidence(r)
                    self.store.save_engine_state(student_id, engine_to_dict(eng))
        return {"student_id": student_id, "source": source, "applied": applied, "duplicate": duplicate}

    # ------------------------------------------------------------------ teach-back suggestions (D55)
    def teachback_needs(self, student_id: str, skills: Optional[list[str]] = None,
                        now: Optional[str] = None) -> dict[str, Any]:
        """Skills a teach-back would help most and why (assessment_agent/teachback_rules.py). Read-only: the
        engine state is not saved."""
        from .teachback_rules import needs

        safe_id(student_id, "student_id")
        when = datetime.fromisoformat(now) if now else (_CLOCK() if _CLOCK is not None else __import__("demo_clock").now().astimezone())
        _, eng = self._engine(student_id)
        known = [s for s in (skills or []) if CAT.get().has(s)]
        return {"student_id": student_id, "needs": needs(eng, when, known or None)}

    # ------------------------------------------------------------------ blueprints
    def _planner(self, student_id: str) -> TopicPlanner:
        used = [(it.course_code, it.topic_matched) for it in self.store.iter_items(student_id, "validated")
                if it.topic_matched]
        return TopicPlanner(self.kb, used)

    def build_blueprint(self, student_id: str, assessment_type: str, cells: Optional[list[dict[str, Any]]] = None,
                        skills: Optional[list[str]] = None, n_items: Optional[int] = None) -> dict[str, Any]:
        """Deterministic. `cells` overrides the automatic gap-driven blueprint:
        [{skill, bloom_level, format, course_code?, topics?: [...], count?, difficulty_band?, reason?}]"""
        if assessment_type not in ASSESSMENT_TYPES:
            raise ServiceError("INVALID_REQUEST", f"assessment_type must be one of {sorted(ASSESSMENT_TYPES)}")
        p, eng = self._engine(student_id)
        planner = self._planner(student_id)
        out: list[Cell] = []
        if cells:
            for i, c in enumerate(cells):
                out.append(self._cell_from_spec(p, eng, assessment_type, c, i))
        else:
            bad = [s for s in skills or [] if not self.catalog.has(s)]
            if bad:
                raise ServiceError("INVALID_REQUEST", f"unknown skills {bad}: use skill ids from the catalogue "
                                                      "(assessment.capabilities / assessment.list_skills)")
            out = build_blueprint(p, assessment_type, skills=skills, n_items=n_items)
        slots = []
        for c in out:
            pool = tuple(getattr(c, "topic_pool", ()) or ())
            for _ in range(c.count):
                t = planner.pick(c.course_code, allowed=pool, covered=lambda x, c=c: self._bank_covers(c, x))                     if c.course_code else ""
                slots.append({**replace(c, topic=t, count=1).as_dict(), "topic_pool": list(pool)})
        return {"student_id": student_id, "assessment_type": assessment_type, "n_slots": len(slots),
                "slots": slots, "note": "pass `slots` to assessment.generate_items"}

    def _bank_covers(self, cell: Cell, topic: str) -> bool:
        """Whether the question bank has a question to write this cell's topic from (the writer's own lookup)."""
        from .writer import bank_for
        return bool(bank_for(self, {**cell.as_dict(), "topic": topic}))

    def _cell_from_spec(self, p: StudentProfile, eng: Engine, at: str, c: dict[str, Any], i: int) -> Cell:
        skill, fmt, bloom = c.get("skill"), c.get("format"), c.get("bloom_level")
        if not self.catalog.has(skill):
            raise ServiceError("INVALID_REQUEST", f"cells[{i}].skill {skill!r} is not a catalogue skill id")
        if fmt not in FORMATS:
            raise ServiceError("INVALID_REQUEST", f"cells[{i}].format must be one of {list(FORMATS)}")
        if bloom not in BLOOM:
            raise ServiceError("INVALID_REQUEST", f"cells[{i}].bloom_level must be 1..6")
        course = c.get("course_code") or ""
        topics = tuple(c.get("topics") or ())
        if course:
            chunk = self.kb.by_course(course)
            if chunk is None:
                raise ServiceError("INVALID_REQUEST", f"cells[{i}].course_code {course!r} is not in the KB")
            bad = [t for t in topics if t not in chunk.topics]
            if bad:
                raise ServiceError("INVALID_REQUEST", f"cells[{i}].topics not on {course} syllabus: {bad}")
        elif topics:
            raise ServiceError("INVALID_REQUEST", f"cells[{i}].topics need a course_code")
        st = eng.ensure(skill)
        band = c.get("difficulty_band") or difficulty_band(st.p_l)
        if band not in C.DIFFICULTY_BAND_LOGIT:
            raise ServiceError("INVALID_REQUEST", f"cells[{i}].difficulty_band must be easy|medium|hard")
        cell = Cell(p.respondent_id, at, skill, int(bloom), band, fmt, int(c.get("count") or 1),
                    p.target_for(skill), round(st.p_l, 3), str(c.get("reason") or f"requested by caller ({at})"),
                    course_code=course)
        cell.topic_pool = topics  # type: ignore[attr-defined]
        return cell

    # ------------------------------------------------------------------ generation (background jobs)
    def generate_items(self, student_id: str, slots: list[dict[str, Any]], shared: bool = False) -> dict[str, Any]:
        """Starts a background job: one checked question per slot (from build_blueprint), see writer.py.

        ``shared``: the items go to the shared bank (``student_id`` NULL), which onboarding's diagnostic reads.
        ``student_id`` then only hosts the job; its profile does not frame the questions (see run_job)."""
        self._profile(student_id)  # must be in the shared record
        if not slots:
            raise ServiceError("INVALID_REQUEST", "slots is empty; call assessment.build_blueprint first")
        self.settings.require()
        job = {"job_id": f"job-{uuid.uuid4().hex[:12]}", "kind": "generate_items", "student_id": student_id,
               "status": "queued", "created_at": _now(), "n_slots": len(slots), "done_slots": 0,
               "validated_item_ids": [], "rejected_item_ids": [], "failed_slots": [], "error": None,
               "prompt_version": PROMPT_VERSION_FULL, "shared": bool(shared)}
        self.store.save_job(job)
        from .writer import run_job

        self._jobs.submit(run_job, self, job, student_id, slots, _now)
        return {"job_id": job["job_id"], "status": "queued", "n_slots": len(slots),
                "poll": "assessment.get_job"}

    def get_job(self, job_id: str) -> dict[str, Any]:
        return self.store.load_job(job_id)

    # ------------------------------------------------------------------ item bank
    def list_items(self, student_id: Optional[str] = None, status: Optional[str] = "validated",
                   skill: Optional[str] = None, course_code: Optional[str] = None,
                   assessment_type: Optional[str] = None, limit: int = 100,
                   topic: Optional[str] = None) -> dict[str, Any]:
        rows = []
        for it in self.store.iter_items(student_id, status):
            if skill and it.skill_primary != skill:
                continue
            if topic and it.topic_matched != topic:  # one syllabus line: a topic quiz (D132)
                continue
            if course_code and it.course_code != course_code:
                continue
            if assessment_type and it.cell.get("assessment_type") != assessment_type:
                continue
            rows.append({"item_id": it.item_id, "status": it.status, "format": it.format, "skill": it.skill_primary,
                         "skill_name": self.catalog.name(it.skill_primary),
                         "bloom_level": it.bloom_level, "course_code": it.course_code, "topic": it.topic_matched,
                         "difficulty_b0": it.difficulty_b0, "expected_time_s": it.expected_time_s,
                         "assessment_type": it.cell.get("assessment_type"), "student_id": it.cell.get("student_id"),
                         "stem_preview": it.stem[:140]})
        return {"count": len(rows), "items": rows[: max(1, min(limit, 1000))]}

    def get_item(self, item_id: str, include_key: bool = False) -> dict[str, Any]:
        it = self.store.load_item(item_id)
        if not include_key:
            return {"view": "student", "item": student_view(it)}
        d = it.to_dict()
        return {"view": "full", "item": d,
                "validator_failures": [k for k, v in it.gen_meta.get("validator", {}).items() if not v.get("ok", True)]}

    # ------------------------------------------------------------------ sessions
    def start_session(self, student_id: str, assessment_type: str, item_ids: list[str],
                      serve: Optional[str] = None, min_items: Optional[int] = None,
                      max_items: Optional[int] = None, skill: Optional[str] = None) -> dict[str, Any]:
        if assessment_type not in ASSESSMENT_TYPES:
            raise ServiceError("INVALID_REQUEST", f"assessment_type must be one of {sorted(ASSESSMENT_TYPES)}")
        serve = serve or DEFAULT_SERVE[assessment_type]
        if serve not in SERVE_RULES:
            raise ServiceError("INVALID_REQUEST", f"serve must be one of {SERVE_RULES}")
        if not item_ids:
            raise ServiceError("INVALID_REQUEST", "item_ids is empty")
        items = [self.store.load_item(i) for i in dict.fromkeys(item_ids)]
        bad = [it.item_id for it in items if it.status != "validated"]
        if bad:
            raise ServiceError("ITEM_NOT_SERVABLE", f"only validated items can be served; not validated: {bad}")
        at = ASSESSMENT_TYPES[assessment_type]
        skill = skill or items[0].skill_primary
        with self.store.lock(student_id):
            p, eng = self._engine(student_id)
            for it in items:
                eng.register(it)
            eng.freeze_window()
            exp, margin = expected_score(eng.predict(it) for it in items)
            sess = {
                "session_id": f"sess-{uuid.uuid4().hex[:12]}", "student_id": student_id,
                "assessment_type": assessment_type, "context": at.context, "serve": serve, "skill": skill,
                "min_items": int(min_items or (2 if serve == "adaptive" else len(items))),
                "max_items": int(max_items or (at.items_max if serve == "adaptive" else len(items))),
                "pool": [it.item_id for it in items], "remaining": [it.item_id for it in items],
                "served": [], "pending": None, "attempts": [], "status": "open",
                "expected_score_before": {"value": round(exp, 2), "margin": round(margin, 2), "of": len(items)},
                "created_at": _now(), "finished_at": None, "stop_reason": None, "items_served": 0,
                "prompt_version": PROMPT_VERSION_FULL, "judge_prompt_version": JUDGE_PROMPT_VERSION,
            }
            self.store.save_session(sess)
            self.store.save_engine_state(student_id, engine_to_dict(eng))
        return {"session_id": sess["session_id"], "serve": serve, "pool_size": len(items),
                "min_items": sess["min_items"], "max_items": sess["max_items"],
                "expected_score_before": sess["expected_score_before"]}

    def next_item(self, student_id: str, session_id: str) -> dict[str, Any]:
        with self.store.lock(student_id):
            sess = self.store.load_session(student_id, session_id)
            if sess["status"] != "open":
                return {"done": True, "stop_reason": sess["stop_reason"]}
            if sess["pending"]:
                it = self.store.load_item(sess["pending"]["item_id"])
                return {"done": False, "seq": sess["pending"]["seq"], "item": student_view(it),
                        "p_hat": sess["pending"]["p_hat"], "note": "already served; awaiting submit_attempt"}
            if not sess["remaining"] or len(sess["served"]) >= sess["max_items"]:
                return {"done": True, "stop_reason": "pool exhausted" if not sess["remaining"] else "max items reached",
                        "next": "assessment.finish_session"}
            p, eng = self._engine(student_id)
            items = [self.store.load_item(i) for i in sess["remaining"]]
            if sess["serve"] == "adaptive":
                nxt = min(items, key=lambda it: abs(eng.predict(it) - 0.5 - 0.5 * it.guess_c))
                rule = "max information (p_hat nearest the midpoint between guess floor and 1)"
            else:
                nxt = items[0]
                rule = "fixed order"
            seq = len(sess["served"]) + 1
            sess["pending"] = {"item_id": nxt.item_id, "seq": seq, "p_hat": round(eng.predict(nxt), 3),
                               "p_hat_frozen": round(eng.predict(nxt, frozen=True), 3), "shown_at": _now(),
                               "selection_rule": rule}
            self.store.save_session(sess)
        return {"done": False, "seq": seq, "item": student_view(nxt), "p_hat": sess["pending"]["p_hat"],
                "selection_rule": rule}

    def submit_attempt(self, student_id: str, session_id: str, item_id: str, submission: dict[str, Any]
                       ) -> dict[str, Any]:
        with self.store.lock(student_id):
            sess = self.store.load_session(student_id, session_id)
            if sess["status"] != "open":
                raise ServiceError("SESSION_CLOSED", f"session {session_id} is {sess['status']}")
            pend = sess["pending"]
            if not pend or pend["item_id"] != item_id:
                raise ServiceError("NOT_SERVED", f"item {item_id} is not the item awaiting an answer "
                                                 f"(pending: {pend and pend['item_id']}); call next_item first")
            it = self.store.load_item(item_id)
            sub = dict(submission or {})
            sub.setdefault("t_shown", None if sub.get("response_time_s") is not None else pend["shown_at"])
            try:
                judge = self.validator_llm() if it.format in ("short_text", "rubric_task") else None
                ev = grade(it, sub, judge_llm=judge)
            except GradingError as e:
                raise ServiceError("GRADING_ERROR", str(e)) from e
            p, eng = self._engine(student_id)
            theta_before = eng.ensure(sess["skill"]).theta
            out = eng.process(it, ev, pend["p_hat"])
            attempt = {"attempt_id": f"{session_id}-att{pend['seq']:02d}", "seq": pend["seq"], "item_id": item_id,
                       "item_version": it.version, "context": sess["context"], "p_hat": pend["p_hat"],
                       "p_hat_frozen": pend["p_hat_frozen"], "selection_rule": pend["selection_rule"],
                       **{k: v for k, v in ev.items() if k not in ("judge_runs",)},
                       "judge_runs": ev.get("judge_runs"), **out}
            sess["attempts"].append(attempt)
            sess["served"].append(item_id)
            sess["remaining"] = [i for i in sess["remaining"] if i != item_id]
            sess["pending"] = None
            sess["items_served"] = len(sess["served"])
            served_items = [self.store.load_item(i) for i in sess["served"]]
            stop, check = self._stop_check(sess, eng, theta_before, out["evidence_weight"],
                                           p.target_for(sess["skill"]), served_items)
            attempt["stop_check"] = check
            if stop:
                sess["stop_reason"] = stop
            self.store.save_engine_state(student_id, engine_to_dict(eng))
            self.store.save_session(sess)
        correct_key = (next((o.option_id for o in it.options if o.correct), None) if it.options else it.answer_key)
        return {
            "attempt_id": attempt["attempt_id"], "score": out["score"], "score_note": out["score_note"],
            "evidence_weight": out["evidence_weight"], "w_factors": out["w_factors"],
            "failure_layer": out["failure_layer"], "layer_evidence": out["layer_evidence"],
            "misconception": out["misconception"], "skill_updates": out["skill_updates"],
            "feedback": {"correct_answer": correct_key if it.format not in ("short_text", "rubric_task") else None,
                         "explanation": it.explanation, "judge_runs": ev.get("judge_runs"),
                         "injection_detected": (ev.get("judge_meta") or {}).get("injection_detected", False)},
            "stop_check": check, "next": "assessment.finish_session" if stop else "assessment.next_item",
            "stop_reason": stop,
            # code items: how many unit tests the answer passed in the sandbox (the tests themselves stay hidden)
            "tests": ({"passed": sum(bool(x) for x in ev["test_results"]), "total": len(ev["test_results"]),
                       "error": str(ev.get("test_error") or "")[:200]}
                      if it.format == "code" and ev.get("test_results") is not None else None),
        }

    @staticmethod
    def _stop_check(sess: dict[str, Any], eng: Engine, theta_before: float, w: float, target: int,
                    served_items: list[Item]) -> tuple[str, str]:
        n = len(sess["served"])
        skill = sess["skill"]
        if sess["serve"] == "adaptive" and n >= sess["min_items"] and skill in eng.states:
            # Standard CAT rule: stop when SE(theta) is small enough; secondary: the estimate stopped moving
            # (only on an engaged answer: a zero-weight answer leaves theta unchanged by construction).
            se = eng.theta_se(skill, served_items)
            d = abs(eng.states[skill].theta - theta_before)
            check = f"SE={se:.2f} (cutoff {WARMUP_SE_CUTOFF}), |d theta|={d:.3f}"
            if se <= WARMUP_SE_CUTOFF:
                return f"SE {se:.2f} <= {WARMUP_SE_CUTOFF}", check
            if d < WARMUP_DELTA_THETA_STOP and w > 0:
                return f"estimate stopped moving (|d theta| {d:.3f})", check
        elif sess["serve"] == "until_gate" and skill in eng.states:
            st = eng.states[skill]
            band = TARGET_TO_BAND.get(min(max(target, 1), 2), "low")  # practice reaches at most the Mid band
            check = (f"gate[{band}]: m={st.mastery[band]:.2f} (>= {C.MASTERY_TAU}), P(L)={st.p_l:.2f} "
                     f"(>= {C.P_MASTERY_BAR}), engaged={st.engaged}, correct@band={st.band_correct.get(band, 0)}, "
                     f"open_confident_error={st.open_confident_error}")
            if st.mastered(band):
                return f"mastery gate passed at {band} band", check
            if wheel_spin(eng.outcomes[skill]):
                return "wheel-spin detected", check
        else:
            check = f"{n}/{sess['max_items']} items"
        if n >= sess["max_items"]:
            return "max items reached", check
        if not sess["remaining"]:
            return "pool exhausted", check
        return "", check

    def finish_session(self, student_id: str, session_id: str) -> dict[str, Any]:
        with self.store.lock(student_id):
            sess = self.store.load_session(student_id, session_id)
            p, eng = self._engine(student_id)
            att = sess["attempts"]
            scores = [a["score"] for a in att]
            engaged = [a for a in att if a["evidence_weight"] > 0]
            lg = eng.learning_gain([a["score"] for a in engaged], [a["p_hat_frozen"] for a in engaged])
            exp, margin = expected_score(a["p_hat"] for a in att)
            result = {
                "items_served": len(att), "actual_score": round(sum(scores), 2),
                "expected_score_served": {"value": round(exp, 2), "margin": round(margin, 2)},
                "expected_score_before": sess["expected_score_before"],
                "learning_gain": lg, "rte_response_time_effort": round(
                    sum(1 for a in att if not a["rapid_guess"]) / max(1, len(att)), 3),
                "layer_error_rate": eng.layer_error_rate(),
                "goal_readiness": {g: eng.goal_readiness(g) for g in (p.goals or [])},
            }
            if sess["assessment_type"] == "checkpoint" and att:
                pct = sum(scores) / len(att)
                result["checkpoint_outcome"] = {"outcome": "strong" if pct >= 0.7 else "weak", "share": round(pct, 3),
                                                "rule": "strong >= 70% (placeholder)"}
            if sess["status"] == "open":
                sess["status"] = "finished"
                sess["finished_at"] = _now()
                sess["stop_reason"] = sess["stop_reason"] or ("finished by caller" if sess["remaining"]
                                                              else "pool exhausted")
                sess["pending"] = None
            sess["result"] = result
            self.store.save_session(sess)
        touched = sorted({self.store.load_item(a["item_id"]).skill_primary for a in att})
        return {"session_id": session_id, "status": sess["status"], "stop_reason": sess["stop_reason"],
                **result, "skills_touched": touched,
                "signals": [s for s in eng.snapshot(_now()) if s["skill"] in touched]}

    def get_session(self, student_id: str, session_id: str) -> dict[str, Any]:
        return self.store.load_session(student_id, session_id)

    # ------------------------------------------------------------------ stateless judge
    def run_samples(self, item_id: str, code: str, language: str = "python") -> dict[str, Any]:
        """Run the student's code against the item's visible sample tests only. Stateless: no evidence, no grade."""
        from .grading import _strip_fences
        from .polyglot import LANGUAGES, run as run_other, same
        from .validator import _run, function_name
        it = self.store.load_item(item_id)
        language = (language or "python").lower()
        if it.format != "code":
            raise ServiceError("INVALID_REQUEST", f"item {item_id} is {it.format}; only code items run")
        if language not in LANGUAGES:
            raise ServiceError("INVALID_REQUEST", f"language must be one of {list(LANGUAGES)}")
        if not C.ENABLE_CODE_EXEC:
            raise ServiceError("INVALID_REQUEST", "server-side code execution is disabled (ASSESS_ENABLE_CODE_EXEC=0)")
        src = _strip_fences(code or "")
        if not src.strip():
            raise ServiceError("INVALID_REQUEST", "no code to run")
        samples = sample_tests(it)
        if language == "python":
            outs, err = _run(src, samples, function_name(it.stem) or function_name(it.reference_solution))
        else:
            outs, err = run_other(src, language, it.stem, samples)
        results = []
        for i, t in enumerate(samples):
            o = outs[i] if outs is not None and i < len(outs) else None
            failed = isinstance(o, dict) and "error" in o
            results.append({"input": t["input"], "expected": t["expected"],
                            "output": None if failed or outs is None else o,
                            "error": (o["error"] if failed else (err or None) if outs is None else None),
                            "passed": bool(outs is not None and not failed and same(o, t["expected"]))})
        return {"item_id": item_id, "language": language, "results": results, "error": err or None,
                "passed": sum(r["passed"] for r in results), "total": len(results),
                "hidden": max(0, len(it.unit_tests) - len(samples))}

    def grade_open_answer(self, item_id: str, answer: str, scratchpad: str = "") -> dict[str, Any]:
        it = self.store.load_item(item_id)
        if it.format not in ("short_text", "rubric_task"):
            raise ServiceError("INVALID_REQUEST", f"item {item_id} is {it.format}; only open answers are judged")
        try:
            out = judge_answer(it, answer, scratchpad, self.validator_llm())
        except GradingError as e:
            raise ServiceError("GRADING_ERROR", str(e)) from e
        total = sum(r.weight for r in it.rubric) or 1.0
        score = sum(r.weight * out["criterion_credit"].get(r.criterion_id, 0.0) for r in it.rubric) / total
        return {"item_id": item_id, "score": round(score, 3), **out}

    # ------------------------------------------------------------------ catalogue
    def capabilities(self) -> dict[str, Any]:
        cat = self.catalog
        return {"skills": {"count": len(cat.skills), "families": cat.report.get("families"),
                           "note": "skill ids are the recommender's (sk_* engine, nc_* non-course, cs_* course "
                                   "skills); list them with assessment.list_skills"},
                "formats": list(FORMATS), "bloom_levels": BLOOM,
                "assessment_types": {k: {"bloom": [v.bloom_min, v.bloom_max], "items": [v.items_min, v.items_max],
                                         "max_item_time_s": v.max_item_time_s, "default_serve": DEFAULT_SERVE[k],
                                         "description": v.description} for k, v in ASSESSMENT_TYPES.items()},
                "goals": {"count": len(cat.goals)},
                "courses": {"count": sum(1 for c in self.kb.chunks if c.course_code), **(self.kb.report or {})},
                "llm_configured": bool(self.settings.models and self.settings.api_keys),
                "server_code_execution": C.ENABLE_CODE_EXEC,
                "prompt_version": PROMPT_VERSION_FULL, "judge_prompt_version": JUDGE_PROMPT_VERSION}

    def list_skills(self, query: str = "", kind: Optional[str] = None, goal: Optional[str] = None,
                    course_code: Optional[str] = None, limit: int = 50) -> dict[str, Any]:
        """Catalogue skills matching a name fragment, a kind (HARD | NONCOURSE | COURSE), a goal's needs or a
        course's skills."""
        cat = self.catalog
        ids = list(cat.skills)
        if goal:
            if goal not in cat.goals:
                raise ServiceError("NOT_FOUND", f"goal {goal!r} not in the catalogue")
            ids = [s for s in cat.goals[goal].targets]
        if course_code:
            ids = [s for s in cat.skills_for_course(course_code) if s in ids]
        q = query.strip().lower()
        rows = [{"skill_id": s, "name": cat.skills[s].name, "kind": cat.skills[s].kind,
                 "family": cat.skills[s].family, **({"target": cat.target(goal, s)} if goal else {})}
                for s in ids if (not q or q in s.lower() or q in cat.skills[s].name.lower())
                and (not kind or cat.skills[s].kind == kind)]
        return {"count": len(rows), "skills": rows[: max(1, min(limit, 1000))]}

    def list_goals(self, query: str = "") -> dict[str, Any]:
        cat = self.catalog
        q = query.strip().lower()
        rows = [{"goal_id": g.id, "name": g.name, "skills": len(g.targets), "essential": len(g.essential)}
                for g in cat.goals.values() if not q or q in g.id.lower() or q in g.name.lower()]
        return {"count": len(rows), "goals": rows}

    def quiz_topic_check(self, course_code: str, topic: str, skill: str = "") -> dict[str, Any]:
        """Can questions be written on this course topic (D132)? ``syllabus_topic``: the syllabus line a quiz slot
        must name (the topic itself, the line before a " — " detail, or the KB's own syllabus match);
        ``bank_questions``: how many question-bank questions the writer would build its variants from, found the way
        the writer finds them (writer.bank_for). Zero: no question would be written. ``ready_items``: validated
        questions on that line already. No model."""
        from .writer import bank_for
        self.data()
        out: dict[str, Any] = {"course_code": course_code, "topic": topic, "syllabus_topic": None,
                               "bank_questions": 0, "ready_items": 0}
        chunk = self.kb.by_course(course_code)
        if chunk is None:
            return {**out, "reason": "COURSE_NOT_IN_KB"}
        head = topic.split(" — ", 1)[0].strip()
        line = (topic if topic in chunk.topics else head if head in chunk.topics
                else self.kb.match_topic(topic, chunk))
        if not line:
            return {**out, "reason": "NOT_ON_SYLLABUS"}
        cell = {"skill": skill if skill and self.catalog.has(skill) else "", "course_code": course_code, "topic": line}
        n_bank = len(bank_for(self, cell)) if C.BANK_EXEMPLARS > 0 else 0
        ready = sum(1 for it in self.store.iter_items(None, "validated")
                    if it.course_code == course_code and it.topic_matched == line)
        return {**out, "syllabus_topic": line, "bank_questions": n_bank, "ready_items": ready,
                **({} if n_bank or ready else {"reason": "NO_BANK_QUESTIONS"})}

    def search_topics(self, query: str, prefer: Optional[list[str]] = None, limit: int = 12) -> dict[str, Any]:
        """Syllabus topics matching typed words, across the courses in the KB (deterministic, no model). Each hit is a
        topic a quiz can be grounded in: its course, the exact syllabus line, and the skill it builds (the course skill
        whose name shares most words with the topic, else the course's first). The student's own courses rank first.
        A course whose title matches also offers its whole syllabus as one hit (topic "")."""
        import re as _re
        stop = {"the", "and", "for", "with", "of", "to", "in", "on", "a", "an", "basics", "introduction", "intro"}
        def toks(x: str) -> set[str]:
            return {t for t in _re.findall(r"[a-z0-9]+", (x or "").lower()) if len(t) > 2 and t not in stop}
        q = toks(query)
        if not q:
            return {"query": query, "hits": []}
        qs = (query or "").strip().lower()
        # hybrid (D84): a syllabus line close in meaning also counts ("entropy problems" -> the second-law topic).
        # Only where the orchestrator configured hybrid matching; otherwise exactly the word match below.
        tvec, qv, vmin = {}, None, 1.0
        try:
            from orchestrator.retrieval import hybrid as _hy
            h = _hy.current()
            if h is not None and h.bank is not None:
                tvec, vmin = h.bank.labels("topic"), float(_hy.cfg("entity_min"))
                qv = h.qvec(query) if tvec else None
        except Exception:  # noqa: BLE001
            tvec, qv = {}, None
        pref = {c.upper() for c in prefer or []}
        # the student's departments (from their courses' prefixes) rank next: a ChE student's "thermodynamics" is
        # CHE221 before AE341
        depts = {_re.match(r"[A-Z]+", c).group() for c in pref if _re.match(r"[A-Z]+", c)}
        hits: list[tuple[float, dict[str, Any]]] = []
        seen_courses: set[str] = set()
        for ch in self.kb.chunks:
            code = ch.course_code
            if not code or not ch.skill_ids or code in seen_courses:
                continue
            seen_courses.add(code)
            m = _re.match(r"[A-Z]+", code.upper())
            boost = 0.35 if code.upper() in pref else 0.2 if m and m.group() in depts else 0.0
            def skill_for(text: str) -> str:
                tt = toks(text)
                return max(ch.skill_ids, key=lambda sk: len(tt & toks(self.catalog.name(sk) or sk))) if tt else ch.skill_ids[0]
            title_overlap = len(q & toks(ch.title)) / len(q)
            if title_overlap >= 0.99 or qs == code.lower():
                sk = ch.skill_ids[0]
                hits.append((1.0 + boost, {"course_code": code, "course_title": ch.title, "topic": "",
                                           "skill_id": sk, "skill_name": self.catalog.name(sk)}))
            for topic in ch.topics:
                tt = toks(topic)
                if not tt:
                    continue
                overlap = len(q & tt)
                # prefix matches too: "thermo" finds "thermodynamics"
                partial = sum(1 for w in q - tt if any(x.startswith(w) or w.startswith(x) for x in tt if len(w) > 3))
                score = (overlap + 0.6 * partial) / len(q) + (0.3 if qs and qs in topic.lower() else 0.0)
                if qv is not None:
                    from orchestrator.retrieval.hybrid import norm_label
                    tv = tvec.get(norm_label(topic))
                    cos = float(tv @ qv) if tv is not None else -1.0
                    if cos >= vmin:  # mapped onto the word scale: the floor 0.5 at vmin, 1.0 at a perfect match
                        score = max(score, 0.5 + 0.5 * (cos - vmin) / max(1e-6, 1.0 - vmin))
                if score < 0.5:
                    continue
                sk = skill_for(topic)
                hits.append((score + boost, {"course_code": code, "course_title": ch.title, "topic": topic,
                                             "skill_id": sk, "skill_name": self.catalog.name(sk)}))
        hits.sort(key=lambda h: (-h[0], h[1]["course_code"], h[1]["topic"]))
        out, keys = [], set()
        for sc, h in hits:
            k = (h["course_code"], h["topic"].lower())
            if k in keys:
                continue
            keys.add(k)
            out.append({**h, "score": round(sc, 3), "yours": h["course_code"].upper() in pref})
            if len(out) >= max(1, min(int(limit), 30)):
                break
        return {"query": query, "hits": out}

    def course(self, course_code: str) -> dict[str, Any]:
        c = self.kb.by_course(course_code)
        if c is None:
            raise ServiceError("NOT_FOUND", f"course {course_code!r} not in the KB")
        subject = subject_skills(c.skill_ids)
        return {"course_code": c.course_code, "title": c.title, "skills": list(c.skill_ids),
                "skill_names": [self.catalog.name(s) for s in c.skill_ids],
                "subject_skills": subject, "quiz_skill": (subject or list(c.skill_ids) or [None])[0],
                "code_skill": code_subject(subject) or (subject or list(c.skill_ids) or [None])[0],
                "credits": c.credits, "prerequisite": c.prerequisite, "topics": list(c.topics),
                "references": c.references, "origin": c.origin}


def subject_skills(skill_ids: Any) -> list[str]:
    """A course's own subject skills: its skills minus the generic programming ones (assessment.catalogue.
    generic_skills), so a CHE642 coding quiz credits numerical methods, not data structures and algorithms."""
    import re
    pats = [re.compile(p) for p in (CAT.settings().get("catalogue", {}).get("generic_skills") or [])]
    return [s for s in skill_ids if not any(p.search(s) for p in pats)]


def code_subject(subject: list[str]) -> str | None:
    """The subject skill a coding quiz on the course practises (assessment.catalogue.code_subject)."""
    import re
    pat = CAT.settings().get("catalogue", {}).get("code_subject")
    return next((s for s in subject if pat and re.search(pat, s)), None)
