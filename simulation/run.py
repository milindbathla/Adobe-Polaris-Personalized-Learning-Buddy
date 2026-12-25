"""python -m simulation.run [--run-id SIM_ID] [--model openrouter/openai/gpt-4o] [--quick]

End-to-end simulation of student S1 on the real stack:
  preflight (LLM ping, Supabase checks) -> onboarding failure cases -> onboarding of S1 through OnboardingService
  -> readback -> handoff to the orchestrator (ingest_onboarding) -> Supabase retrieval per track (role kb_reader)
  -> recommender (gateway tools) -> calendar -> learning-buddy conversation -> replanning scenarios A-E -> reports.

The assessment engine is replaced by DisabledAssessment: any attempt to use it is refused and audited. Every step
is appended to simulation_runs/<SIM_ID>/ as it happens, so an interrupted run can be inspected.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
import traceback
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
IST = timezone(timedelta(hours=5, minutes=30))
SID = "S1"
DEFAULT_MODEL = "openrouter/openai/gpt-5.4"


class SimClock:
    def __init__(self, t: datetime):
        self.t = t

    def __call__(self) -> datetime:
        return self.t

    def advance(self, **kw: Any) -> datetime:
        self.t = self.t + timedelta(**kw)
        return self.t


class S:  # the run's shared objects (filled phase by phase)
    pass


# ====================================================================================== setup
VELONA_BASE = "https://velona.in/v1"   # OpenAI-compatible gateway (velona.in docs); model ids are provider/model


def configure_env(model: str, provider: str = "openrouter") -> dict[str, Any]:
    """Process-local settings for this run. .env is never edited.

    provider=velona: LiteLLM's OpenAI-compatible route ("openai/<velona model id>") to VELONA_BASE with the key
    stored in .env as ``velona``; e.g. --model openai/gpt-4o -> LLM_MODEL=openai/openai/gpt-4o."""
    before = {k: os.environ.get(k) for k in ("LLM_MODEL", "ORCH_RETRIEVAL", "ORCH_BUDDY")}
    import backend.app.db.database  # noqa: F401  loads .env (real env vars win)
    from_env = os.environ.get("LLM_MODEL")
    if provider == "velona":
        key = os.environ.get("velona") or os.environ.get("VELONA_API_KEY")
        if not key:
            raise SystemExit("--provider velona needs the key in .env (variable 'velona')")
        os.environ["LLM_API_KEY"] = key
        os.environ["LLM_API_BASE"] = VELONA_BASE
        model = f"openai/{model}"
    os.environ["LLM_MODEL"] = model
    os.environ["ORCH_LLM_TIMEOUT_S"] = "90"
    os.environ["LLM_REASONING_EFFORT"] = ""
    os.environ["ORCH_RETRIEVAL"] = "1"
    os.environ["ORCH_BUDDY"] = "1"
    os.environ["ORCH_ASYNC_AGENT"] = "0"
    os.environ["AGENT_SHARED_CALENDAR"] = "1"
    os.environ.pop("CALENDAR_STUDENTS_DIR", None)
    os.environ.pop("RECOMMENDATION_STUDENTS_DIR", None)
    return {"llm_model_in_env_file": from_env, "llm_model_used": model, "llm_provider": provider,
            "llm_api_base": os.environ.get("LLM_API_BASE") or None, "process_env_before": before}


def config_snapshot(extra: dict[str, Any]) -> dict[str, Any]:
    from urllib.parse import urlsplit

    from .recorder import SECRET_NAME
    keys = ["LLM_MODEL", "LLM_API_KEY", "LLM_API_BASE", "LLM_API_KEYS", "EMBEDDING_MODEL", "LLM_TIMEOUT_S",
            "LLM_MAX_RETRIES", "LLM_MAX_WORKERS", "LLM_GEN_TEMPERATURE", "ORCH_RETRIEVAL", "ORCH_BUDDY",
            "ORCH_ASYNC_AGENT", "ORCH_LLM_TIMEOUT_S", "DATABASE_URL", "KB_DATABASE_URL", "RETRIEVAL_DATABASE_URL",
            "NEXT_PUBLIC_SUPABASE_URL", "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY", "velona", "DB_TIMEZONE"]
    out = {}
    for k in keys:
        v = os.environ.get(k)
        if v is None:
            out[k] = {"set": False}
        elif SECRET_NAME.search(k):
            d: dict[str, Any] = {"set": bool(v), "length": len(v), "value": "<redacted>"}
            if "://" in v:
                p = urlsplit(v)
                d.update(scheme=p.scheme, host=p.hostname, port=p.port, database=(p.path or "").lstrip("/"),
                         user_is_set=bool(p.username))
            out[k] = d
        else:
            out[k] = {"set": True, "value": v}
    return {**extra, "env": out}


# ====================================================================================== preflight
def preflight(s: Any) -> None:
    rec = s.rec
    from orchestrator.llm.client import LiteLLMBackend

    from .hooks import TracingBackend
    model = os.environ["LLM_MODEL"]
    # Velona: the brief asks for it; the .env holds a bare key named "velona" and nothing else, so the endpoint
    # (https://velona.in/v1, from velona.in's docs) is supplied by --provider velona
    vel = os.environ.get("velona")
    on_velona = (os.environ.get("LLM_API_BASE") or "").startswith(VELONA_BASE)
    rec.check("Velona provider configured (endpoint + model usable by LiteLLM)",
              on_velona, {"velona_key_present": bool(vel), "endpoint": os.environ.get("LLM_API_BASE") or None,
                          "model": model, "how": "simulation --provider velona (process env only; .env unchanged)",
                          "code_references": "none in the engines (grep -i velona: no matches)"},
              component="config/LLM provider",
              on_fail={"message": "Velona API cannot be used: .env has only a variable named 'velona' (a key) - no "
                                  "base URL, no model name, and no code reads it.",
                       "category": "configuration", "severity": "high", "pre_existing": True,
                       "root_cause": "The provider was never wired: LiteLLM needs a model string and (for a "
                                     "non-standard provider) an api_base; the repository has neither and the "
                                     "variable name does not follow the LLM_* convention.",
                       "fix_required": "Set LLM_MODEL=<litellm-provider>/<model>, LLM_API_KEY=<velona key>, "
                                       "LLM_API_BASE=<velona OpenAI-compatible base URL> in .env (no code change).",
                       "status": "Unresolved",
                       "limitations": "Run used the user-selected model through the configured OpenRouter key."})
    inner = LiteLLMBackend(model, os.environ.get("LLM_API_KEY") or "", os.environ.get("LLM_API_BASE") or None,
                           None, float(os.environ.get("ORCH_LLM_TIMEOUT_S", "90")))
    s.backend = TracingBackend(inner, rec, provider="velona (LiteLLM, OpenAI-compatible)" if on_velona
                               else "openrouter (LiteLLM)")
    with rec.span("preflight", "LLM/LiteLLM", "ping", input={"model": model}, swallow=True) as o:
        txt, tin, tout = s.backend.complete("preflight.ping", 'Reply with exactly this JSON: {"ok": true}', "ping",
                                            None, 0.0)
        o["output"] = {"text": txt[:200], "prompt_tokens": tin, "completion_tokens": tout,
                       "strict_schema_mode": inner.strict}
    s.llm_ok = o["status"] == "ok"
    rec.check("LLM reachable through LiteLLM", s.llm_ok, {"model": model})

    import psycopg
    from psycopg.rows import dict_row

    from backend.app.db.database import database_url
    url = database_url()
    s.db_url = url
    with rec.span("preflight", "Supabase", "connect+schema", swallow=True) as o:
        with psycopg.connect(url, row_factory=dict_row, connect_timeout=20) as c:
            c.read_only = True
            who = c.execute("select current_user as u, version() as v").fetchone()
            ext = [r["extname"] for r in c.execute("select extname from pg_extension")]
            need = ["kb.catalogue_course", "kb.course", "kb.skill", "kb.goal_profile", "kb.resource",
                    "kb.placement_resource", "kb.entity_embedding", "kb.entity_search", "kb.concept",
                    "kb.concept_neighbor", "kb.v_course_card", "kb.v_resource", "kb.v_goal", "kb.v_skill",
                    "kb.academic_event", "student.student", "student.engine_doc", "onboarding.session",
                    "orchestrator.persona_entry", "assessment.item"]
            have = {f"{r['table_schema']}.{r['table_name']}" for r in c.execute(
                "select table_schema, table_name from information_schema.tables")}
            counts = {}
            for t in need:
                if t in have:
                    counts[t] = c.execute(f"select count(*) as n from {t}").fetchone()["n"]
            emb = c.execute("select model, dims, count(*) as n from kb.entity_embedding group by 1,2").fetchall()
            fns = [r["proname"] for r in c.execute(
                "select p.proname from pg_proc p join pg_namespace n on n.oid=p.pronamespace where n.nspname='kb'")]
            s1 = {"student.student": c.execute("select count(*) as n from student.student where student_id=%s",
                                               (SID,)).fetchone()["n"],
                  "onboarding.session": c.execute("select count(*) as n from onboarding.session where student_id=%s",
                                                  (SID,)).fetchone()["n"]}
        o["output"] = {"user": who["u"], "server": who["v"][:60], "extensions": ext,
                       "missing_tables": [t for t in need if t not in have], "row_counts": counts,
                       "embeddings": emb, "kb_functions": fns, "s1_existing": s1}
    s.pre = o.get("output") or {}
    rec.check("Supabase reachable and authenticated", o["status"] == "ok", s.pre.get("user"))
    if o["status"] != "ok":
        return
    rec.check("required KB / student tables present", not s.pre["missing_tables"], s.pre["missing_tables"],
              component="Supabase schema",
              on_fail={"category": "schema", "severity": "high", "pre_existing": True,
                       "root_cause": "migrations not applied on Supabase", "fix_required": "apply backend/migrations"})
    rec.check("engine course table kb.course populated", (s.pre["row_counts"].get("kb.course") or 0) > 0,
              s.pre["row_counts"].get("kb.course"), component="Supabase KB",
              on_fail={"message": "kb.course has 0 rows on Supabase: the engine's own course table was never "
                                  "seeded there; the recommender plans only from courses derived at read time "
                                  "(kb_sources: minor courses etc.)",
                       "category": "knowledge base", "severity": "high", "pre_existing": True,
                       "root_cause": "The Supabase database was migrated and partly ingested but `make seed` (engine "
                                     "KB: data/kb/engine/che_bt -> kb.course) was not run against it.",
                       "fix_required": "Run the engine-KB seed loader against DATABASE_URL (make seed / "
                                       "backend.app.seed) after review; read-only in this simulation.",
                       "status": "Unresolved"})
    rec.check("pgvector available for vector search", "vector" in s.pre["extensions"], s.pre["extensions"],
              component="Supabase vector search",
              on_fail={"message": "No pgvector extension: vectors are stored as float arrays "
                                  "(kb.entity_embedding.vector ARRAY) and similarity uses a precomputed neighbour "
                                  "graph (kb.concept_neighbor), not an ANN index.",
                       "category": "vector search", "severity": "low", "pre_existing": True,
                       "root_cause": "Design choice (onboarding/DESIGN.md section 3): no model call at query time.",
                       "fix_required": "None required for correctness; pgvector would only be needed for query-time "
                                       "embeddings.", "status": "Unresolved",
                       "limitations": "Query text is placed by lexical anchors only."})
    # query-side embeddings: the index is ollama/nomic-embed-text; is a query embedder reachable?
    from orchestrator.retrieval.service import embedder_from_env
    emb, emb_model = embedder_from_env()
    rec.check("query-time embedder for retrieval (same model as the stored vectors)", emb is not None,
              {"stored_models": s.pre["embeddings"], "query_embedder": emb_model,
               "EMBEDDING_MODEL": os.environ.get("EMBEDDING_MODEL") or None}, component="retrieval embeddings",
              on_fail={"message": "No query-time embedder: stored vectors are ollama/nomic-embed-text (768d) but no "
                                  "Ollama server is reachable and EMBEDDING_MODEL is empty, so chat retrieval runs "
                                  "lexical + trigram only.",
                       "category": "embedding compatibility", "severity": "medium", "pre_existing": True,
                       "root_cause": "Vectors were built offline with a local Ollama model; this machine runs none.",
                       "fix_required": "Run Ollama with nomic-embed-text (OLLAMA_API_BASE) or accept lexical "
                                       "retrieval.", "status": "Unresolved"})
    with rec.span("preflight", "Supabase", "kb_reader read-only role", swallow=True) as o:
        from orchestrator.retrieval.db import reader_from_env
        r = reader_from_env()
        rows, _ = r.rows("select current_user as u, current_setting('default_transaction_read_only') as ro")
        try:
            r.rows("insert into kb.skill (id, name) values ('sim_probe_should_fail', 'x')")
            wrote = True
        except Exception as e:  # noqa: BLE001  expected: read-only / no privilege
            wrote = False
            r.close()
            r = reader_from_env()
            o["decision"] = f"write refused as expected: {type(e).__name__}"
        o["output"] = {"role": rows[0]["u"], "read_only": rows[0]["ro"], "write_possible": wrote}
        s.reader = r
    rec.check("retrieval session is read-only (kb_reader)", (o.get("output") or {}).get("write_possible") is False,
              o.get("output"))
    if getattr(s, "continuing", None):
        rec.check("S1 exists from the earlier run (returning student)", s.pre["s1_existing"]["student.student"] == 1,
                  {**s.pre["s1_existing"], "continue_from": s.continuing})
    else:
        rec.check("student S1 does not already exist (no real record to protect)",
                  s.pre["s1_existing"]["student.student"] == 0 and s.pre["s1_existing"]["onboarding.session"] == 0,
                  s.pre["s1_existing"])


# ====================================================================================== the stack
def build_stack(s: Any) -> None:
    rec = s.rec
    from agent_gateway.app import build_registry
    from agent_gateway.calendar_tools import CalendarBundle
    from onboarding.service import OnboardingService
    from orchestrator.kernel.orchestrator import Orchestrator
    from orchestrator.llm.client import StructuredLLM
    from orchestrator.retrieval.service import Retrieval
    from recommendation_system.src.pg_store import PgStore
    from recommendation_system.src.service import RecommendationService

    from .hooks import DisabledAssessment

    with rec.span("harness", "stack", "build") as o:
        cal_dir = s.run_dir / "calendar" / "store"
        shutil.copytree(ROOT / "calander object" / "data" / "seeds", cal_dir / "seeds")
        (cal_dir / "students").mkdir(parents=True, exist_ok=True)
        s.cal = CalendarBundle(str(cal_dir), str(cal_dir / "students"))
        s.store = PgStore(s.db_url)
        t0 = time.perf_counter()
        s.kb = s.store.load_kb()
        kb_ms = round((time.perf_counter() - t0) * 1000)
        s.rec_svc = RecommendationService(store=s.store)
        s.assess = DisabledAssessment(rec)
        s.registry = build_registry(s.assess, s.rec_svc, str(s.run_dir / "gateway_audit.jsonl"), s.cal)
        # the assessment engine's BKT is not a mastery source in this run (it is disabled)
        s.store.mastery_source = None
        _trace_registry(s)
        s.retrieval = Retrieval(s.reader, s.kb, None, None) if getattr(s, "reader", None) else None
        s.llm = StructuredLLM(s.backend)
        s.orc = Orchestrator(s.registry, s.rec_svc, llm=s.llm, clock=s.clock, async_agent=False, buddy=True,
                             retrieval=s.retrieval)
        s.svc = OnboardingService(s.db_url, clock=s.clock, rec_store=s.store, on_commit=s.orc.ingest_onboarding,
                                  event_sink=s.orc.receive_onboarding_event)
        o["output"] = {"kb_load_ms": kb_ms, "programme": s.kb.structure.programme.id,
                       "courses": len(s.kb.structure.courses), "skills": len(s.kb.competency.skills),
                       "goals": len(s.kb.competency.goal_profiles), "resources": len(s.kb.content.resources),
                       "tools": len(s.registry.tools), "orchestrator_memory": type(s.orc.files).__name__,
                       "retrieval": bool(s.retrieval), "calendar_dir": str(cal_dir)}
    s.course_info = _course_info(s.kb)
    from recommendation_system.src.graph import JSONGraphLoader
    g = JSONGraphLoader().load(s.kb, strict=False)
    rec.check("recommender knowledge graph builds on the Supabase KB", not g.problems,
              {"problems": g.problems[:20], "pending_references": len(g.pending_references),
               "pending_examples": g.pending_references[:8]}, component="recommendation_system graph")
    rec.write_json("retrieval/kb_pending_references.json", g.pending_references)


def _course_info(kb: Any) -> dict[str, dict[str, Any]]:
    skills_of: dict[str, set] = {}
    for t in kb.competency.topics:
        if t.course_code:
            skills_of.setdefault(t.course_code, set()).update(x.skill_id for x in t.teaches)
    return {c.code: {"title": c.title, "dept": c.dept, "credits": c.credits, "type": c.type,
                     "skills": sorted(skills_of.get(c.code, set())), "prereq": c.prereq_expr}
            for c in kb.structure.courses}


def _trace_registry(s: Any) -> None:
    reg, rec = s.registry, s.rec
    orig = reg.execute

    def execute(name: str, args: Optional[dict[str, Any]] = None, caller: str = "anonymous") -> dict[str, Any]:
        t0 = time.perf_counter()
        env = orig(name, args, caller)
        rec.jsonl("tool_calls.jsonl", {
            "timestamp": __import__("simulation.recorder", fromlist=["now_wall"]).now_wall(),
            "sim_time": rec.sim_now(), "phase": rec.phase, "step": rec.step, "tool": name, "caller": caller,
            "arguments": json.loads(json.dumps(args or {}, default=str))
            if len(json.dumps(args or {}, default=str)) < 4000 else {"_truncated": json.dumps(args, default=str)[:4000]},
            "ok": env.get("ok"), "error": env.get("error"), "message": (env.get("message") or "")[:1000],
            "result_preview": json.dumps(env.get("result"), default=str)[:1500] if env.get("ok") else None,
            "ms": round((time.perf_counter() - t0) * 1000, 1)})
        if not env.get("ok") and env.get("error") not in ("ASSESSMENT_DISABLED", "NOT_FOUND"):
            rec.error(component=f"gateway tool {name}", category="tool execution", severity="medium",
                      message=f"{name} -> {env.get('error')}: {(env.get('message') or '')[:800]}",
                      operation=f"tool:{name}", trigger={"caller": caller, "arg_keys": sorted(args or {})})
        return env

    reg.execute = execute  # type: ignore[method-assign]


def tool(s: Any, name: str, args: dict[str, Any]) -> Any:
    env = s.registry.execute(name, args, caller="simulation-ui")
    if not env.get("ok"):
        raise RuntimeError(f"{name}: {env.get('error')}: {env.get('message')}")
    return env["result"]


# ====================================================================================== onboarding
def onboarding_failures(s: Any) -> None:
    from pydantic import ValidationError

    from onboarding.models import AnswerIn
    from onboarding.service import OnboardingError, OnboardingService

    from .onboarding_driver import OnboardingDriver, Plan
    rec = s.rec
    results = []

    def case(name: str, expect: str, fn) -> None:
        t0 = time.perf_counter()
        try:
            out = fn()
            res = {"case": name, "expected": expect, "outcome": "accepted", "detail": str(out)[:600]}
        except (OnboardingError, ValidationError, Exception) as e:  # noqa: BLE001
            res = {"case": name, "expected": expect, "outcome": "rejected",
                   "detail": f"{type(e).__name__}: {str(e)[:600]}"}
        res["ms"] = round((time.perf_counter() - t0) * 1000, 1)
        results.append(res)
        rec.jsonl("onboarding/onboarding_events.jsonl", {"label": "failure-case", "stage": "failure_test", **res,
                                                         "timestamp": __import__("simulation.recorder", fromlist=["now_wall"]).now_wall()})

    case("incorrect student id (S1 not in the record)", "rejected", lambda: s.svc.start(student_id=SID))
    case("malformed new student id", "rejected", lambda: s.svc.start(new_student_id="S-ONE"))
    case("both student_id and new_student_id", "rejected", lambda: s.svc.start(student_id="S1024", new_student_id=SID))
    case("invalid answer schema (unknown field)", "rejected",
         lambda: AnswerIn(question_id="programme", selected=["x"], bogus=1))
    case("Supabase persistence failure (unreachable database)", "rejected",
         lambda: OnboardingService("postgresql://nobody:nothing@127.0.0.1:1/none?connect_timeout=3").start())

    # a throwaway session (never committed: no student is created) for the per-question validation cases
    d = OnboardingDriver(s.svc, rec, label="failure-cases")
    view = d.start()
    s.failure_session = view.session_id
    bad: dict[str, Any] = {
        "programme": AnswerIn(question_id="programme", selected=["__other__"], other_text="Underwater Basket Weaving"),
        "year_of_study": AnswerIn(question_id="year_of_study", selected=["__other__"], other_text="thirteenth"),
        "current_term": AnswerIn(question_id="current_term", selected=["__other__"], other_text="Semester 13"),
        "manual_courses": AnswerIn(question_id="manual_courses", value="XYZ999 A 2025-ODD\nBSE211 2025-ODD"),
        "hours_per_week": AnswerIn(question_id="hours_per_week", selected=["__other__"], other_text="200 hours"),
        "resume_upload": None, "gradesheet_upload": None,
    }
    plan = Plan()

    def failure_plan(q: Any, state: dict[str, Any]):
        if q.id in bad and bad[q.id] is not None:
            return "answer", bad[q.id], None, "failure-test", f"invalid input for {q.id}"
        if q.id in ("resume_upload", "gradesheet_upload"):
            return "answer", AnswerIn(question_id=q.id, selected=["__skip__"]), None, "failure-test", "optional: skipped"
        return plan(q, state)

    # invalid single answers that the service must reject outright
    q0 = view.question
    case("answer to a question that is not the current one", "rejected",
         lambda: s.svc.answer(view.session_id, AnswerIn(question_id="review", selected=["build"])))
    case("option value that does not exist", "rejected",
         lambda: s.svc.answer(view.session_id, AnswerIn(question_id=q0.id, selected=["not_an_option"])))
    first = AnswerIn(question_id=q0.id, selected=["yes"], idempotency_key="sim-dup-key-1")
    case("first submission of an answer", "accepted", lambda: s.svc.answer(view.session_id, first))
    case("duplicate submission (same idempotency key)", "accepted as no-op ('already recorded')",
         lambda: s.svc.answer(view.session_id, first).notice)
    view = s.svc.current(view.session_id)
    view = d.run(view, failure_plan, max_steps=60)
    st = (s.svc.store.session(view.session_id) or {}).get("state") or {}
    results.append({"case": "session state after invalid answers", "outcome": "inspected",
                    "detail": {"profile": st.get("profile"), "missing_inputs": st.get("missing_inputs"),
                               "assumptions": st.get("assumptions_and_conflicts"),
                               "pending_references": (st.get("ledger") or {}).get("pending_references"),
                               "ledger_rows": [(r.get("code"), r.get("status"), r.get("in_catalogue"))
                                               for r in (st.get("ledger") or {}).get("courses") or []],
                               "hours_per_week": (st.get("constraints") or {}).get("hours_per_week"),
                               "final_notice": view.notice, "done": view.done, "step": view.step}})
    try:
        s.svc.pause(view.session_id)
    except Exception:  # noqa: BLE001
        pass
    rec.write_json("onboarding/failure_cases.json", results)
    hours = (st.get("constraints") or {}).get("hours_per_week")
    rec.check("onboarding rejects an impossible weekly-hours answer (200 h/week)", hours is None or hours <= 168,
              {"stored_hours_per_week": hours}, component="onboarding validation",
              on_fail={"message": f"'200 hours' per week was accepted and stored as hours_per_week={hours}",
                       "category": "student profile validation", "severity": "medium", "pre_existing": True,
                       "root_cause": "onboarding/flow.py h_hours only rejects negative numbers; there is no upper "
                                     "bound (a week has 168 hours).",
                       "fix_required": "Bound hours_per_week in h_hours (e.g. 0-80 from config) and add it to "
                                       "missing_inputs otherwise.", "status": "Unresolved"})
    blocked = view.notice and "Can't build" in view.notice
    rec.check("commit blocked when the programme is not in the catalogue", bool(blocked) or not view.done,
              {"notice": view.notice, "done": view.done})
    s.failure_results = results


def onboarding_main(s: Any) -> None:
    from .onboarding_driver import OnboardingDriver, Plan
    rec = s.rec
    d = OnboardingDriver(s.svc, rec, label="S1")
    rec.write_text("onboarding/onboarding_transcript.md",
                   "# Onboarding transcript: student S1\n\nEvery question below was produced by the real "
                   "onboarding service (onboarding/service.py, the same calls as /api/onboarding). Answers come "
                   "from the supplied S1 profile; provenance in italics.\n")
    view = d.start(new_student_id=SID)
    s.onb_session = view.session_id
    plan = Plan("true_programme")
    blocked_once: dict[str, Any] = {}

    def on_blocked(v: Any) -> Any:
        """Commit refused. S1 hits this with BSBE: go back to the programme question and pick the only programme
        the engine has (the brief's CHE template), recorded as an engine proxy, then confirm again."""
        if blocked_once:
            return v
        blocked_once["notice"] = v.notice
        st = (s.svc.store.session(v.session_id) or {}).get("state") or {}
        rec.error(component="onboarding / programme", category="BSBE curriculum data", severity="high",
                  pre_existing=True,
                  message=f"Onboarding cannot complete for a BSBE student: {v.notice}",
                  trigger={"programme_answer": plan.programme_mode, "profile": st.get("profile"),
                           "missing_inputs": st.get("missing_inputs")},
                  root_cause="kb.programme holds one programme (BTECH_CHE). h_programme fuzzy-matches the typed "
                             "programme against it (similarity >= 0.45) and otherwise leaves programme_id unset; "
                             "commit.build_records then refuses. The engine KB (structure, slots, rulebook "
                             "capabilities) exists only for B.Tech ChE.",
                  fix_required="Ingest a BSBE programme (kb.programme row + BSBE:BT template -> engine structure, "
                               "slots, offerings) with kb_builder.engine_kb, then onboarding offers it.",
                  status="Unresolved",
                  limitations="Simulation continues with BTECH_CHE as an explicitly labelled engine proxy; the "
                              "degree plan (semester courses) is therefore a ChE plan and invalid for S1.")
        plan.programme_mode = "engine_proxy"
        d.say("\n> **Commit refused:** " + str(v.notice) + "  \n> S1 goes back and picks the only programme the "
              "engine offers (B.Tech ChE) as the *engine proxy* for the CHE template the brief mentions.\n")
        d.edit("programme")
        return s.svc.current(v.session_id)

    view = d.run(s.svc.current(view.session_id), plan, max_steps=80, on_blocked=on_blocked)
    s.onb_view = view
    rec.write_json("onboarding/final_step_view.json", view.model_dump(mode="json"))
    rec.check("onboarding completed and committed", bool(view.done and (view.progress or {}).get("status") ==
                                                         "committed"), view.progress)
    st = (s.svc.store.session(view.session_id) or {}).get("state") or {}
    s.onb_state = st
    # the typed "B.Tech BSBE" answer: refused (good) or silently matched to the ChE programme (a mis-mapping)?
    first = s.svc.store.conn().execute(
        "SELECT other_text, resolved, invalid_at FROM onboarding.answer WHERE session_id = %s AND question_id = "
        "'programme' ORDER BY answer_id LIMIT 1", (view.session_id,)).fetchone()
    silent = bool(first and first["other_text"] and not blocked_once and
                  ((first["resolved"] or {}).get("match") or {}).get("s", 0) >= 0.45)
    rec.check("typed BSBE programme is not silently mapped to another programme", not silent,
              {"answer": dict(first) if first else None, "commit_was_refused": bool(blocked_once)},
              component="onboarding / programme",
              on_fail={"message": "The typed programme 'B.Tech BSBE' was fuzzy-matched to B.Tech in Chemical "
                                  "Engineering without asking", "category": "course mapping", "severity": "high",
                       "pre_existing": True,
                       "root_cause": "h_programme accepts the closest kb.programme name at trigram similarity >= "
                                     "0.45; generic words ('B.Tech in ... Engineering') carry the match.",
                       "fix_required": "Confirm a fuzzy programme match with the student, or match on department "
                                       "code.", "status": "Unresolved"})
    rec.snapshot("onboarding_state", st)


def load_returning(s: Any, prev_run: str) -> None:
    """S1 was onboarded by ``prev_run``; read that committed session (no onboarding call is repeated)."""
    row = s.svc.store.conn().execute(
        "SELECT session_id, state FROM onboarding.session WHERE student_id = %s AND status = 'committed' "
        "AND invalid_at IS NULL ORDER BY updated_at DESC LIMIT 1", (SID,)).fetchone()
    s.onb_state = (row or {}).get("state") or {}
    s.onb_session = (row or {}).get("session_id")
    s.rec.write_text("onboarding/onboarding_transcript.md",
                     f"# Onboarding\n\nNot repeated in this run: S1 was onboarded in `{prev_run}` (session "
                     f"`{s.onb_session}`); see simulation_runs/{prev_run}/onboarding/. This run re-reads the persisted "
                     "profile below (onboarding_profile.json, onboarding_validation.json).\n")
    s.rec.check("returning student: committed onboarding session found", row is not None, s.onb_session)


def onboarding_validate(s: Any) -> None:
    from . import profile_s1 as P
    rec = s.rec
    st_rec = s.store.load_inputs(SID)
    report = s.svc.latest_report(SID)
    persona = [e.model_dump(mode="json") for e in s.orc.persona.all(SID)]
    prof = st_rec.profile
    # onboarding stores the catalogue spelling (BSE211 -> BSE211A, sheet_code kept): compare without the section letter
    norm = lambda c: re.sub(r"[A-Z]$", "", c) if re.match(r"^[A-Z]+\d+[A-Z]$", c) else c  # noqa: E731
    completed = {norm(c.code) for c in prof.completed_courses}
    current = {norm(c) for c in prof.current_courses}
    exp_completed = {c for sem in (1, 2, 3, 4) for c in P.BSBE_TEMPLATE[sem]}
    exp_current = set(P.BSBE_TEMPLATE[5])
    goals = [g.model_dump(mode="json") for g in st_rec.goals.active_goals]
    persona_text = " ".join((e.get("text") or "") + json.dumps(e.get("value") or {}) for e in persona).lower()
    report_text = json.dumps(report or {}, default=str).lower()
    allx = persona_text + report_text
    v = {
        "student_id_is_S1": prof.student_id == SID,
        "programme_is_BSBE": prof.programme_id.upper().find("BSBE") >= 0,
        "programme_stored": prof.programme_id,
        "year_is_3": prof.current_year == 3,
        "term_is_2026_ODD": prof.current_term == "2026-ODD",
        "cgpa_is_8.7": abs((prof.cpi or 0) - 8.7) < 1e-6,
        "completed_courses_match_BSBE_sem1_4": sorted(exp_completed - completed) == [],
        "completed_missing": sorted(exp_completed - completed), "completed_unexpected": sorted(completed - exp_completed),
        "current_courses_match_sem5": exp_current <= current, "current_stored": sorted(current),
        "career_goal_sde_saved": any(g["profile_ref"] in ("g_software_sde", "track:SWE-02", "track:SWE-01")
                                     for g in goals),
        "game_design_goal_saved": any(g["profile_ref"] in P.TRACKS["game"]["goal_ids"] for g in goals),
        "video_editing_goal_saved": any(g["profile_ref"] in P.TRACKS["video"]["goal_ids"] for g in goals),
        "goals_stored": [(g["profile_ref"], g["stream"], g.get("target_date")) for g in goals],
        "interests_preserved": "game" in allx and ("youtube" in allx or "content" in allx),
        "youtube_200k_preserved": "200" in allx and "youtube" in allx,
        "skyesports_internship_preserved": "skyesports" in allx,
        "sde_prep_status_preserved": "never" in allx or "no structured" in allx or "not seriously" in allx,
        "editing_objective_preserved": "editing" in allx,
        "game_design_objective_preserved": "game design" in allx,
        "weekly_hours_total_19": (st_rec.preferences.hours_per_week or 0) == 19,
        "weekly_hours_stored": st_rec.preferences.hours_per_week,
        "weekly_split_6_13_preserved": bool(re.search(r"\b6\b.*\b13\b", allx)),
        "math_exclusion_preserved": "math" in allx,
        "no_fabricated_grades": all(not c.grade for c in prof.completed_courses),
        "no_fabricated_mastery": all(getattr(m, "basis", None) in (None, "self_report") for m in
                                     st_rec.mastery.skills.values()),
        "mastery_entries": {k: v.model_dump() for k, v in st_rec.mastery.skills.items()},
    }
    rec.write_json("onboarding/onboarding_validation.json", v)
    rec.write_json("onboarding/onboarding_profile.json", {
        "read_back_via": ["PgStore.load_inputs('S1') (recommender store interface)",
                          "OnboardingService.latest_report('S1')", "Orchestrator.persona.all('S1')"],
        "profile": prof.model_dump(mode="json"), "goals": st_rec.goals.model_dump(mode="json"),
        "preferences": st_rec.preferences.model_dump(mode="json"), "mastery": st_rec.mastery.model_dump(mode="json"),
        "assess_v1_report": report, "persona_entries": persona})
    labels = {"programme_is_BSBE": ("BSBE curriculum data", "high"),
              "completed_courses_match_BSBE_sem1_4": ("course mapping", "high"),
              "current_courses_match_sem5": ("course mapping", "medium"),
              "game_design_goal_saved": ("goal mapping", "high"), "video_editing_goal_saved": ("goal mapping", "high"),
              "weekly_split_6_13_preserved": ("time allocation", "high"),
              "weekly_hours_total_19": ("student profile validation", "medium"),
              "skyesports_internship_preserved": ("profile persistence", "medium"),
              "youtube_200k_preserved": ("profile persistence", "medium"),
              "sde_prep_status_preserved": ("profile persistence", "medium"),
              "math_exclusion_preserved": ("profile persistence", "high")}
    stored = {kk: vv for kk, vv in v.items() if not isinstance(vv, bool) and kk != "mastery_entries"}
    for k, val in v.items():
        if isinstance(val, bool):
            cat = labels.get(k)
            rec.check(f"onboarding readback: {k}", val, stored, component="onboarding readback",
                      on_fail={"category": cat[0], "severity": cat[1], "pre_existing": True,
                               "message": f"Persisted S1 profile fails '{k}'",
                               "root_cause": "see onboarding_validation.json and final_report section 2",
                               "status": "Unresolved"} if cat else None)
    s.validation = v
    # handoff
    ho = (report or {}).get("handoff") or {}
    rec.check("handoff to the orchestrator (ingest_onboarding) succeeded", bool(ho.get("handed_off_at")),
              {k: ho.get(k) for k in ("status", "plan_built", "plan_version", "plan_error", "last_error", "attempts",
                                      "entries_written")},
              component="onboarding -> orchestrator handoff",
              on_fail={"category": "agent communication", "severity": "high", "pre_existing": True,
                       "message": f"handoff failed: {ho.get('last_error')}", "status": "Unresolved"})
    rec.check("first plan built at handoff", bool(ho.get("plan_built")),
              {"plan_error": ho.get("plan_error"), "plan_version": ho.get("plan_version")},
              component="handoff -> recommender",
              on_fail={"category": "recommendation generation", "severity": "high", "pre_existing": True,
                       "message": f"no plan at handoff: {ho.get('plan_error')}", "status": "Unresolved"})
    s.handoff = ho


# ====================================================================================== state helpers
def state_view(s: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    try:
        st = s.store.load_inputs(SID)
        out["profile"] = {"programme": st.profile.programme_id, "term": st.profile.current_term,
                          "completed": len(st.profile.completed_courses), "current": st.profile.current_courses}
        out["goals"] = [(g.profile_ref, g.stream, g.status, str(g.target_date)) for g in st.goals.active_goals]
        out["priority_stack"] = [(w.stream, w.weight) for w in st.goals.priority_stack]
        out["preferences"] = st.preferences.model_dump(mode="json")
        out["mastery_n"] = len(st.mastery.skills)
    except Exception as e:  # noqa: BLE001
        out["student_error"] = f"{type(e).__name__}: {e}"
    try:
        p = s.rec_svc.get_plan(SID)["plan"]
        wp = p.get("weekly_plan") or {}
        out["plan"] = {"version": p["plan_version"], "trigger": p["trigger"], "goals": p["active_goal_refs"],
                       "weekly_items": [(i["ref_id"], i["minutes"], i["stream"], (i.get("reason_trace") or {}).get(
                           "gap_skill")) for i in wp.get("items") or []],
                       "budget_minutes": wp.get("budget_minutes"),
                       "terms": [(t["term"], [c["code"] for c in t["courses"]]) for t in
                                 (p.get("semester_plan") or {}).get("terms") or []]}
    except Exception as e:  # noqa: BLE001
        out["plan_error"] = f"{type(e).__name__}: {e}"
    try:
        out["persona_active"] = [(e.kind, e.text) for e in s.orc.persona.all(SID) if e.status == "ACTIVE"][:40]
    except Exception as e:  # noqa: BLE001
        out["persona_error"] = str(e)
    try:
        evs = calendar_events(s, s.clock() - timedelta(days=1), s.clock() + timedelta(days=21))
        out["calendar"] = {"study_blocks": sum(1 for e in evs if e.get("type") == "STUDY_BLOCK"
                                               and e.get("status") not in ("CANCELLED",)),
                           "events": len(evs)}
    except Exception as e:  # noqa: BLE001
        out["calendar_error"] = str(e)
    return out


def calendar_events(s: Any, start: datetime, end: datetime) -> list[dict[str, Any]]:
    evs = s.cal.service.store.query(SID, start, end)
    return [e.model_dump(mode="json") for e in evs]


# ====================================================================================== retrieval
RETRIEVAL_QUESTIONS = {
    "sde": ["Which courses teach data structures and algorithms?", "What does the software engineer goal need?",
            "What resources are there for coding interview practice?", "Tell me about the algorithm heavy software roles track"],
    "game": ["Which courses teach computer graphics?", "What does the immersive tech, 3D and game design goal need?",
             "Which courses teach game mechanics and systems?", "What resources are there for game development?"],
    "video": ["Which courses teach video making?", "What does the visual communication and motion design goal need?",
              "What resources are there for video editing?", "Which courses teach compositing and audiovisual editing?"],
}
SQL_PATTERNS = {
    "sde": r"(data structure|algorithm|programming|software|system design|interview|leetcode|coding|operating system|database|computer network)",
    "game": r"(game|graphics|animation|3d|unity|unreal|level design|interactive|virtual reality|simulation)",
    "video": r"(video|film|editing|cinema|motion|storytell|media|audio|sound|visual)",
}


def retrieval_phase(s: Any) -> None:
    from onboarding import similarity as SIM
    from orchestrator.retrieval.models import StudentContext

    from . import profile_s1 as P
    rec = s.rec
    st = s.store.load_inputs(SID)
    ctx = StudentContext(student_id=SID, programme_id=st.profile.programme_id, cpi=st.profile.cpi,
                         current_term=st.profile.current_term,
                         completed=[c.code for c in st.profile.completed_courses],
                         current=list(st.profile.current_courses),
                         goal_refs=[g.profile_ref for g in st.goals.current()],
                         interests=["high-action game design", "YouTube content creation", "video editing"])
    s.retrieved: dict[str, dict[str, Any]] = {}
    for track, spec in P.TRACKS.items():
        out: dict[str, Any] = {"track": track, "chat_retrieval": [], "concept_match": [], "sql": {}}
        if s.retrieval is not None:
            for q in RETRIEVAL_QUESTIONS[track]:
                with rec.span("retrieval_agent", "orchestrator.retrieval", "answer", input={"track": track, "q": q},
                              swallow=True) as o:
                    t0 = time.perf_counter()
                    r = s.retrieval.answer(ctx, q, now=s.clock())
                    row = {"query": q, "search_type": f"plan {r.plan_id} (lexical + trigram entity resolution; "
                                                     "no query embedding)", "ask_type": r.ask_type,
                           "tool_calls": r.tool_calls, "empty_reason": r.empty_reason, "empty_text": r.empty_text,
                           "ms": round((time.perf_counter() - t0) * 1000, 1),
                           "ambiguous": r.ambiguous.model_dump() if r.ambiguous else None,
                           "cards": [{"fact_id": c.fact_id, "entity_ref": c.entity_ref, "type": c.entity_type,
                                      "text": c.text, "score": c.rank_score, "flags": c.flags, "source": c.source,
                                      "math_reason": P.math_reason(code=c.fields.get("code"),
                                                                   title=c.fields.get("title") or c.text,
                                                                   dept=c.fields.get("dept"))}
                                     for c in r.cards]}
                    out["chat_retrieval"].append(row)
                    o["output"] = {"cards": len(row["cards"]), "empty": r.empty_reason}
                    rec.jsonl("retrieval/retrieval_log.jsonl", {"track": track, **row})
        for q in spec["queries"]:
            with rec.span("retrieval_agent", "kb.concept_match", "match", input={"track": track, "q": q},
                          swallow=True) as o:
                t0 = time.perf_counter()
                try:
                    hits = SIM.match(s.reader.conn(), q, ["goal", "skill", "course", "nptel_course", "track", "career"],
                                     top_n=12)
                    via = "kb_reader"
                except Exception as e:  # noqa: BLE001
                    rec.error(component="kb.concept_match as kb_reader", category="knowledge retrieval",
                              message=f"{type(e).__name__}: {e}", exc=e, severity="low", pre_existing=True,
                              root_cause="kb_reader has no EXECUTE on kb.concept_match / SELECT on kb.concept",
                              fix_required="GRANT EXECUTE ON FUNCTION kb.concept_match TO kb_reader (and SELECT on "
                                           "kb.concept*) in a new migration", status="Unresolved")
                    s.reader.close()
                    hits = SIM.match(s.svc.store.conn(), q, ["goal", "skill", "course", "nptel_course", "track",
                                                            "career"], top_n=12)
                    via = "onboarding store connection (read)"
                rows = [{"concept_ref": h.get("concept_ref"), "kind": h.get("kind"), "label": h.get("label"),
                         "engine_id": h.get("engine_id"), "score": h.get("score"),
                         "math_reason": P.math_reason(title=h.get("label"))} for h in hits]
                out["concept_match"].append({"query": q, "search_type": "kb.concept_match (lexical anchors + "
                                             "precomputed nomic-embed neighbour graph)", "via": via,
                                             "ms": round((time.perf_counter() - t0) * 1000, 1), "results": rows})
                rec.jsonl("retrieval/retrieval_log.jsonl", {"track": track, "query": q, "via": via,
                                                            "search_type": "concept_match", "results": rows})
                o["output"] = {"hits": len(rows)}
        pat = SQL_PATTERNS[track]
        sqls = {
            "goal_requirements": ("SELECT goal_id, name, goal_list, requirements FROM kb.v_goal WHERE goal_id = ANY(%s)",
                                  (spec["goal_ids"],)),
            "skills": ("SELECT skill_id, name, skill_list FROM kb.v_skill WHERE skill_id = ANY(%s)",
                       (sorted(spec["skills"]),)),
            "resources": ("SELECT resource_id, title, provider, format, resource_list, url, covers FROM kb.v_resource "
                          "WHERE title ~* %s OR covers::text ~* %s", (pat, pat)),
            "course_cards": ("SELECT code, title, dept, credits, prereq_text, in_engine_kb, in_current_catalogue, "
                             "offered_in FROM kb.v_course_card WHERE in_current_catalogue AND title ~* %s", (pat,)),
            "role_tracks": ("SELECT track_id, track_name, family_name, example_companies, goal_profile_ids, skills "
                            "FROM kb.v_role_track WHERE track_name ~* %s", (pat,)),
            "placement_resources": ("SELECT resource_id, name, resource_type, track_id, url FROM kb.placement_resource "
                                    "WHERE invalid_at IS NULL AND (name ~* %s OR match_text ~* %s OR track_id LIKE %s)",
                                    (pat, pat, "SWE%" if track == "sde" else "none")),
            "nptel_courses": ("SELECT course_id, title FROM kb.nptel_course WHERE invalid_at IS NULL AND title ~* %s",
                              (pat,)),
            "practice_items": ("SELECT id, title, type, topic_ids, skills_evaluated FROM kb.practice_item WHERE "
                               "invalid_at IS NULL AND (title ~* %s OR skills_evaluated::text ~* %s)", (pat, pat)),
        }
        for name, (sql, params) in sqls.items():
            with rec.span("retrieval_agent", "Supabase SQL (kb_reader)", name, input={"track": track},
                          swallow=True) as o:
                t0 = time.perf_counter()
                try:
                    rows, trunc = s.reader.rows(sql, params, cap=200)
                    via = "kb_reader"
                except Exception as e:  # noqa: BLE001
                    s.reader.close()
                    rec.error(component=f"Supabase read {name} as kb_reader", category="knowledge retrieval",
                              message=f"{type(e).__name__}: {str(e)[:500]}", exc=e, severity="low",
                              pre_existing=True, root_cause="kb_reader lacks SELECT on this relation",
                              fix_required="grant SELECT to kb_reader in a migration if chat needs it",
                              status="Unresolved")
                    c = s.svc.store.conn()
                    rows, trunc = c.execute(sql, params).fetchall()[:200], False
                    via = "onboarding store connection (read)"
                for r in rows:
                    r["math_reason"] = P.math_reason(code=r.get("code"), title=r.get("title") or r.get("name"),
                                                     dept=r.get("dept"))
                out["sql"][name] = {"sql": sql, "params": [str(p)[:200] for p in params], "via": via,
                                    "ms": round((time.perf_counter() - t0) * 1000, 1), "rows": len(rows),
                                    "truncated": trunc, "records": rows}
                o["output"] = {"rows": len(rows), "via": via}
        s.retrieved[track] = out
        rec.write_json(f"retrieval/{track}.json", out)
        n_res = out["sql"].get("resources", {}).get("rows", 0) + out["sql"].get("placement_resources", {}).get("rows", 0)
        rec.check(f"Supabase has learning resources for track {track}", n_res > 0,
                  {"resources": out["sql"].get("resources", {}).get("rows"),
                   "placement_resources": out["sql"].get("placement_resources", {}).get("rows")},
                  component="knowledge base coverage",
                  on_fail={"message": f"No resource rows in Supabase for the {spec['label']} track",
                           "category": "missing resources", "severity": "high", "pre_existing": True,
                           "root_cause": "kb.resource / kb.placement_resource hold ChE, DSA and placement material "
                                         "only; creative-skill resources were never ingested.",
                           "fix_required": "Ingest open resources for the track (video editing, game design) with "
                                           "covers -> topics -> skills mappings.", "status": "Unresolved"})


# ====================================================================================== recommendation
def recommend_phase(s: Any, label: str) -> dict[str, Any]:
    from . import analyze as AN
    rec = s.rec
    with rec.span("recommendation_agent", "recommendation_system", f"plan:{label}", swallow=True) as o:
        try:
            got = tool(s, "recommendation.get_plan", {"student_id": SID})
        except RuntimeError as e:
            if "NOT_FOUND" not in str(e):
                raise
            tool(s, "recommendation.replan", {"student_id": SID, "event": "initial",
                                              "now": s.clock().isoformat(), "include_plan": False})
            got = tool(s, "recommendation.get_plan", {"student_id": SID})
        plan = got["plan"]
        gaps = tool(s, "recommendation.get_gaps", {"student_id": SID})["gaps"]
        goals = [g.model_dump(mode="json") for g in s.store.load_inputs(SID).goals.active_goals]
        r = AN.recommendations(plan, goals, s.kb, gaps, s.course_info)
        o["output"] = {"plan_version": plan["plan_version"], "weekly_items": len((plan.get("weekly_plan") or {})
                                                                                 .get("items") or []),
                       "terms": len((plan.get("semester_plan") or {}).get("terms") or []),
                       "by_track": {k: len(v) for k, v in r["by_track"].items()},
                       "math_violations": len(r["math_violations"])}
    if o["status"] != "ok":
        return {}
    out = {"label": label, "plan": plan, "gaps": gaps, "goals": goals, **r}
    rec.write_json(f"recommendations/{label}_raw_plan.json", plan)
    rec.write_json(f"recommendations/{label}_gaps.json", gaps)
    names = {"sde": "sde", "game": "game_development", "video": "video_editing"}
    for t, fname in names.items():
        rows = r["by_track"].get(t, [])
        rec.write_json(f"recommendations/{fname}{'' if label == 'final' else '_' + label}.json",
                       {"track": t, "plan_version": plan["plan_version"], "n": len(rows), "recommendations": rows,
                        "note": None if rows else "the recommender produced nothing for this track"})
    rec.write_json(f"recommendations/combined_plan{'' if label == 'final' else '_' + label}.json",
                   {"plan_version": plan["plan_version"], "active_goal_refs": plan.get("active_goal_refs"),
                    "budget_minutes": (plan.get("weekly_plan") or {}).get("budget_minutes"),
                    "rows": sorted(r["rows"], key=lambda x: (x.get("priority_rank") or 999)),
                    "other_track_rows": len(r["by_track"].get("other", [])),
                    "duplicates": r["duplicates"], "math_violations": r["math_violations"]})
    for t in ("sde", "game", "video"):
        rec.check(f"[{label}] recommendations generated for track {t}", bool(r["by_track"].get(t)),
                  len(r["by_track"].get(t, [])), component="recommendation_system",
                  on_fail={"message": f"[{label}] the recommender produced no item for the {t} track",
                           "category": "recommendation generation", "severity": "high", "pre_existing": True,
                           "root_cause": "see final_report section 5 (goal support / KB content for this track)",
                           "status": "Unresolved"} if label == "final" else None)
    rec.check(f"[{label}] no mathematics course or resource recommended", not r["math_violations"],
              [(m["resource_id"], m.get("title"), m["math_excluded_reason"]) for m in r["math_violations"]][:20],
              component="recommendation_system / maths exclusion",
              on_fail={"message": f"[{label}] {len(r['math_violations'])} mathematics items in the plan",
                       "category": "recommendation generation", "severity": "high", "pre_existing": True,
                       "root_cause": "The recommender has no exclusion constraint for a subject area: the SDE goal "
                                     "requires sk_eng_math, the game goal nc_spatial_mathematics; preferences only "
                                     "carry rejected item ids.",
                       "fix_required": "An excluded-subject constraint (preferences.excluded_skills / depts) "
                                       "honoured by candidates.py and the semester solver.",
                       "status": "Unresolved"})
    s.last_reco = out
    return out


def calendar_phase(s: Any, label: str) -> dict[str, Any]:
    from . import analyze as AN
    rec = s.rec
    start = s.clock() - timedelta(hours=1)
    end = s.clock() + timedelta(days=21)
    evs = calendar_events(s, start, end)
    blocks = [e for e in evs if e.get("type") == "STUDY_BLOCK" and e.get("status") not in ("CANCELLED", "MISSED")]
    academic = [e for e in evs if e.get("type") != "STUDY_BLOCK"]
    plan = (getattr(s, "last_reco", None) or {}).get("plan") or {}
    items = (plan.get("weekly_plan") or {}).get("items") or []
    goals = (getattr(s, "last_reco", None) or {}).get("goals") or []
    chk = AN.schedule_checks(blocks, academic, items, s.kb, goals)
    daily: dict[str, list] = {}
    for b in sorted(blocks, key=lambda e: e["start"]):
        daily.setdefault(b["start"][:10], []).append({"start": b["start"][11:16], "end": b["end"][11:16],
                                                      "title": b.get("title"), "event_id": b.get("event_id")})
    out = {"label": label, "window": [start.isoformat(), end.isoformat()], "study_blocks": blocks,
           "other_events": academic, "daily_schedule": daily, "validation": chk,
           "provisional": True,
           "provisional_reason": "no class timetable was supplied for S1 and the ingested academic calendar has no "
                                 "2026-27-I term; only institute events from kb.academic_event are known"}
    rec.write_json(f"calendar/{'initial_schedule' if label == 'initial' else 'updated_schedule' if label == 'final' else label + '_schedule'}.json", out)
    rec.check(f"[{label}] calendar has study blocks", bool(blocks), len(blocks), component="calendar")
    rec.check(f"[{label}] no overlapping study sessions", not chk["overlaps"], chk["overlaps"][:5],
              component="calendar", on_fail={"category": "calendar scheduling", "severity": "medium",
                                             "pre_existing": True, "message": "overlapping study blocks",
                                             "status": "Unresolved"} if label == "final" else None)
    rec.check(f"[{label}] weekly hours within 19 h total / 6 h SDE / 13 h creative", not chk["limit_violations"],
              chk["limit_violations"][:6], component="calendar / time allocation",
              on_fail={"category": "time allocation", "severity": "high", "pre_existing": True,
                       "message": "weekly study exceeds the supplied per-track limits",
                       "root_cause": "the planner budgets one hours_per_week split by stream weight; it has no "
                                     "per-goal hour cap", "status": "Unresolved"} if label == "final" else None)
    return out


# ====================================================================================== conversation
ACCEPT = ("APPLY", "YES", "CONFIRM", "ACCEPT", "KEEP", "OK", "BOOK")
DECLINE = ("CANCEL", "NO", "THINK_IT_OVER", "DISMISS", "SKIP", "NOT_NOW", "DECLINE")
ASSESS_RX = re.compile(r"\b(test|quiz|assessment|diagnostic|short check|mock)\b", re.I)


def say(s: Any, text: str, *, agent: str = "learning_buddy_agent", label: str = "", accept: bool = True) -> Any:
    from orchestrator.contracts.schemas import CardResponse, TurnRequest
    rec = s.rec
    ses = f"ses-{s.clock():%Y%m%d}"
    n_llm0 = s.backend.n
    n_tools0 = rec.counters.get("tool_calls.jsonl", 0)
    t0 = time.perf_counter()
    try:
        r = s.orc.handle_turn(TurnRequest(student_id=SID, session_id=ses, text=text))
    except Exception as e:  # noqa: BLE001
        err = rec.error(component="orchestrator.handle_turn", category="agent communication", severity="high",
                        message=f"turn crashed: {type(e).__name__}: {e}", exc=e, operation="turn",
                        trigger={"text": text})
        rec.append_text("conversation/conversation_transcript.md",
                        f"\n**S1** ({s.clock():%a %d %b %Y %H:%M}) {label}: {text}\n\n**Buddy**: _(turn crashed, "
                        f"{err})_\n")
        rec.event(agent, "orchestrator", "turn", input=text, status="error", error=err)
        return None
    ms = round((time.perf_counter() - t0) * 1000)
    rows = s.orc.audit.rows(SID)
    # the turn's own command row (actor STUDENT), not the Personalization Agent's memory write that follows it
    last = next((x for x in reversed(rows) if getattr(x, "actor", None) == "STUDENT"), rows[-1] if rows else None)
    audit = last.model_dump(mode="json") if last else None
    rec.append_text("conversation/conversation_transcript.md",
                    f"\n**S1** ({s.clock():%a %d %b %Y %H:%M}){' [' + label + ']' if label else ''}: {text}\n\n"
                    f"**Buddy** ({ms / 1000:.1f}s; {s.backend.n - n_llm0} LLM calls; "
                    f"{rec.counters.get('tool_calls.jsonl', 0) - n_tools0} tool calls; command "
                    f"`{(audit or {}).get('command')}`; decision `{(audit or {}).get('decision_rule')}`): {r.text}\n")
    taps = []
    for card in r.cards:
        opts = [o.option_id for o in card.options]
        blob = f"{card.title} {' '.join(card.summary_lines)}"
        pick, why = None, ""
        if ASSESS_RX.search(blob):
            pick = next((o for o in DECLINE if o in opts), None)
            why = "declined: assessment engine disabled"
        elif accept and card.kind == "CONFIRM":
            pick = next((o for o in ACCEPT if o in opts), None)
            why = "student accepts the change he asked for"
        rec.append_text("conversation/conversation_transcript.md",
                        f"\n> card [{card.kind}/{card.tier}] **{card.title}** - {'; '.join(card.summary_lines[:5])} "
                        f"- options {opts}" + (f" - S1 taps **{pick}** ({why})" if pick else " - no tap") + "\n")
        if pick:
            try:
                rr = s.orc.handle_turn(TurnRequest(student_id=SID, session_id=ses,
                                                   card_response=CardResponse(card_id=card.card_id, option_id=pick)))
                rec.append_text("conversation/conversation_transcript.md", f"\n**Buddy**: {rr.text}\n")
                taps.append({"card": card.card_id, "title": card.title, "option": pick, "why": why, "reply": rr.text})
            except Exception as e:  # noqa: BLE001
                rec.error(component="orchestrator card response", category="agent communication", severity="medium",
                          message=f"{type(e).__name__}: {e}", exc=e, trigger={"card": card.title, "option": pick})
    rec.event(agent, "orchestrator", "turn", input=text,
              output={"reply": r.text, "cards": [c.model_dump(mode="json") for c in r.cards], "taps": taps,
                      "citations": r.citations},
              decision={"command": (audit or {}).get("command"), "decision_rule": (audit or {}).get("decision_rule"),
                        "outcome": (audit or {}).get("outcome")},
              tool_call={"tool_calls": rec.counters.get("tool_calls.jsonl", 0) - n_tools0},
              provider=s.backend.name, duration_ms=ms)
    rec.jsonl("conversation/turns.jsonl", {"label": label, "text": text, "reply": r.text, "ms": ms,
                                           "llm_calls": s.backend.n - n_llm0,
                                           "tool_calls": rec.counters.get("tool_calls.jsonl", 0) - n_tools0,
                                           "cards": [c.model_dump(mode="json") for c in r.cards], "taps": taps,
                                           "audit": audit})
    return r


CONVERSATION = [
    ("context", "Hi! Some context about me: I'm in B.Tech BSBE, not chemical engineering. I can study exactly 6 hours "
                "a week for SDE placement prep and 13 hours a week for game development, game design and video "
                "editing together. Please never put any maths courses in my plan."),
    ("add goal: video", "I also want to get much better at video editing within the next 2 months. I'm a YouTuber "
                        "with 200k subscribers and viewers say my editing is poor."),
    ("add goal: game", "And I want to take my game design to an advanced level over the next 8 months. I design and "
                       "play my own high-action games, and I have a Skyesports game-design internship next summer."),
    ("Q1", "What should I study today?"),
    ("Q2", "How should I prepare for Google or Microsoft placements?"),
    ("Q3", "I have only six hours per week for SDE. Is my current plan realistic?"),
    ("Q4", "What should I improve before joining Skyesports?"),
    ("Q5", "Why have you recommended this game-design resource?"),
    ("Q6", "My viewers say my editing is poor. What should I work on first?"),
    ("Q7", "I completed this week's editing milestone."),
    ("Q8", "I want to spend more time on game design."),
    ("Q9", "Replan my next two weeks."),
    ("Q10", "Show me my progress across all three goals."),
]


def conversation_phase(s: Any, quick: bool) -> None:
    s.rec.write_text("conversation/conversation_transcript.md",
                     "# Learning-buddy conversation: S1\n\nReal turns through Orchestrator.handle_turn (buddy "
                     f"composer on, chat retrieval on, LLM {s.backend.name}). Cards that would book an assessment are "
                     "declined (engine disabled).\n")
    turns = CONVERSATION if not quick else CONVERSATION[:5]
    for label, text in turns:
        before = state_view(s)
        r = say(s, text, label=label)
        after = state_view(s)
        if before.get("plan") != after.get("plan") or before.get("goals") != after.get("goals"):
            s.rec.snapshot(f"after_{label.replace(' ', '_').replace(':', '')}", {"before": before, "after": after})
        s.clock.advance(minutes=7)
        _ = r
    p = s.run_dir / "llm_interactions.jsonl"
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []
    rows = [x for x in rows if x.get("call") not in ("preflight.ping", "embed")]
    errs = [x for x in rows if x.get("status") == "error"]
    s.rec.check("orchestrator LLM calls succeed", bool(rows) and not errs,
                {"ok": len(rows) - len(errs), "errors": len(errs),
                 "error_kinds": sorted({(x.get("error") or "")[:90] for x in errs})[:5]},
                component="LLM/LiteLLM")


# ====================================================================================== replanning
SCENARIOS = [
    ("A", "Editing deadline: two weeks of editing practice done",
     "I've finished two weeks of video editing practice: I did every editing session in my plan, cut two videos "
     "with tighter pacing and J-cuts. What are my next editing milestones?"),
    ("B", "Game-design priority",
     "I want to spend more of my 13 creative hours on game development, about 8 hours on game design and 5 on "
     "editing. Keep SDE at 6 hours."),
    ("C", "SDE time constraint",
     "Six hours a week for SDE is getting hard to maintain with my videos. I can only manage about 4 hours a week "
     "now. What does that do to my placement chances, and please adjust the plan."),
    ("D", "Internship preparation",
     "My Skyesports internship is getting close. Prioritise the game-design and game-development work I should "
     "have ready to show them."),
    ("E", "Goal change",
     "I've changed my priorities: instead of a generic SDE job I want to aim for a gameplay programmer role at a "
     "game studio. Can you switch my goal and replan?"),
]


def replan_phase(s: Any, quick: bool) -> None:
    rec = s.rec
    results = []
    for key, title, text in (SCENARIOS if not quick else SCENARIOS[:2]):
        rec.phase = f"replan_{key}"
        before = state_view(s)
        rec.snapshot(f"scenario_{key}_before", before)
        detail: dict[str, Any] = {}
        if key == "A":
            # two weeks pass; the study blocks in them are marked DONE through the calendar (the app's checklist)
            start = s.clock()
            s.clock.advance(days=14)
            evs = [e for e in calendar_events(s, start - timedelta(days=1), s.clock())
                   if e.get("type") == "STUDY_BLOCK" and e.get("status") == "SCHEDULED"]
            done = 0
            for e in evs:
                try:
                    tool(s, "calendar.user_edit", {"student_id": SID, "payload": {"action": "DONE",
                                                                                   "event_id": e["event_id"]}})
                    done += 1
                except Exception as ex:  # noqa: BLE001
                    rec.error(component="calendar.user_edit DONE", category="calendar scheduling",
                              message=str(ex)[:500], severity="low", trigger={"event": e.get("event_id")})
            detail["blocks_marked_done"] = done
            try:
                detail["nightly"] = s.orc.nightly(SID)
            except Exception as ex:  # noqa: BLE001
                rec.error(component="orchestrator.nightly", category="replanning", message=f"{type(ex).__name__}: {ex}",
                          exc=ex, severity="medium")
        tools0 = rec.counters.get("tool_calls.jsonl", 0)
        q0 = rec.counters.get("supabase_queries.jsonl", 0)
        r = say(s, text, agent="replanning_agent", label=f"scenario {key}")
        after = state_view(s)
        rec.snapshot(f"scenario_{key}_after", after)
        changed = {k: (before.get(k) != after.get(k)) for k in ("goals", "preferences", "plan", "calendar",
                                                                "priority_stack")}
        results.append({"scenario": key, "title": title, "input": text, "reply": getattr(r, "text", None),
                        "triggered": {"commands": [], "tool_calls": rec.counters.get("tool_calls.jsonl", 0) - tools0,
                                      "db_queries": rec.counters.get("supabase_queries.jsonl", 0) - q0},
                        "changed": changed, "before": before, "after": after, "detail": detail})
        s.clock.advance(hours=3)
        x = results[-1]
        rec.check(f"scenario {x['scenario']} ({x['title']}) changed the plan or settings",
                  any(x["changed"].get(k) for k in ("goals", "preferences", "plan", "priority_stack")),
                  x["changed"], component="replanning",
                  on_fail={"category": "replanning", "severity": "medium", "pre_existing": True,
                           "message": f"scenario {x['scenario']}: nothing in goals / preferences / plan changed",
                           "root_cause": "see conversation transcript and audit decision for this turn",
                           "status": "Unresolved"})
    rec.write_json("roadmaps/replanning_scenarios.json", results)
    s.scenarios = results


# ====================================================================================== roadmaps
def roadmap_phase(s: Any) -> None:
    from . import analyze as AN
    rec = s.rec
    reco = getattr(s, "last_reco", None) or {}
    gaps = reco.get("gaps") or []
    hpl = 15.0
    try:
        from onboarding.config import thresholds
        hpl = float(thresholds()["goals"]["hours_per_level"])
    except Exception:  # noqa: BLE001
        pass
    res_rows: list[dict[str, Any]] = []
    topics = {t.id: t for t in s.kb.competency.topics}
    for r in s.kb.content.resources:
        sk = sorted({x.skill_id for cv in r.covers for x in (topics.get(cv.topic_id).teaches
                                                             if topics.get(cv.topic_id) else [])})
        if not AN.P.math_reason(title=r.title, skills=sk, topics=[cv.topic_id for cv in r.covers]):
            res_rows.append({"id": r.id, "title": r.title, "skills": sk, "source": "Supabase engine KB (derived)"})
    start = s.clock().date()

    def need(track: str) -> float:
        spec = AN.P.TRACKS[track]
        return sum(g["gap"] * hpl for g in gaps if (g["skill_id"] in spec["skills"] or g.get("goal_id") in
                                                     spec["goal_ids"]) and not AN.P.math_reason(skills=[g["skill_id"]]))
    alloc = AN.allocation(start, weeks=36, editing_weeks=8, editing_gap_h=need("video"), game_gap_h=need("game"),
                          game_weeks=35)
    rec.write_json("roadmaps/weekly_allocation.json", {
        "policy": "SDE fixed at 6 h (supplied). The 13 creative hours are split by remaining estimated hours / weeks "
                  "to each deadline (editing 8 weeks, game design ~35 weeks), floor 2 h each; after week 8 editing "
                  "keeps 1 h of maintenance. Estimates = level gap x hours_per_level from config (provisional).",
        "estimated_hours_needed": {"video": need("video"), "game": need("game")},
        "weeks": alloc, "source": "derived by the simulation harness (the engine has no per-goal hour budget)"})
    sde_weeks = max(1, (date(2027, 11, 10) - start).days // 7)
    sde = AN.roadmap("sde", gaps, res_rows, [6.0] * sde_weeks, start, "week", hpl, s.kb)
    game = AN.roadmap("game", gaps, res_rows, [w["game_h"] for w in alloc[:35]], start, "week", hpl, s.kb)
    video = AN.roadmap("video", gaps, res_rows, [w["editing_h"] for w in alloc[:8]], start, "week", hpl, s.kb)
    sde["deadline"] = "2027-11-10 (end of 7th-semester classes, kb.academic_event 2027-28-I CLASSES_END)"
    game["deadline"] = (start + timedelta(weeks=35)).isoformat() + " (8 months)"
    video["deadline"] = (start + timedelta(weeks=8)).isoformat() + " (2 months)"
    internship = {"window": "summer 2027 (kb.academic_event 2026-27-II BREAK 2027-05-07 .. 2027-07-25)",
                  "weeks_until_start": (date(2027, 5, 7) - start).days // 7,
                  "game_hours_available_before": round(sum(w["game_h"] for w in alloc[:(date(2027, 5, 7) - start).days // 7]), 1),
                  "game_milestones_due_before": [m["skill"] for m in game["milestones"] if m.get("due_date") and
                                                 m["due_date"] <= "2027-05-07"]}
    rec.write_json("roadmaps/sde_roadmap.json", sde)
    rec.write_json("roadmaps/game_design_8_months.json", {**game, "internship_preparation": internship})
    rec.write_json("roadmaps/video_editing_8_weeks.json", video)
    s.roadmaps = {"sde": sde, "game": game, "video": video, "allocation": alloc, "internship": internship}


# ====================================================================================== assessment audit
def assessment_audit(s: Any) -> None:
    rec = s.rec
    attempts = list(getattr(s.assess, "attempts", []))
    c = s.svc.store.conn()
    db = {}
    for t, q in {"assessment.session": "select count(*) as n from assessment.session where student_id=%s",
                 "assessment.attempt": "select count(*) as n from assessment.attempt where student_id=%s",
                 "assessment.item (student-specific)": "select count(*) as n from assessment.item where student_id=%s"}.items():
        try:
            db[t] = c.execute(q, (SID,)).fetchone()["n"]
        except Exception as e:  # noqa: BLE001
            db[t] = f"n/a ({type(e).__name__})"
    writes = []
    p = s.run_dir / "database_changes.jsonl"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if any(t.startswith("assessment.") for t in row.get("tables") or []):
                writes.append(row)
    st = s.onb_state or {}
    diag = (st.get("diagnostic") or {})
    summary = {"engine_replaced_by": "simulation.hooks.DisabledAssessment (every method refuses)",
               "refused_attempts": attempts, "assessment_db_rows_for_S1": db, "assessment_table_writes": writes,
               "onboarding_diagnostic_status": diag.get("status"), "onboarding_diagnostic_attempts": diag.get("attempts"),
               "mastery_source_detached": s.store.mastery_source is None,
               "no_questions_generated": True if not any("generate" in a["attempted"] for a in attempts) else
               "attempted but refused",
               "no_sessions_started": all((db.get("assessment.session") in (0,), not writes)),
               "no_grading": not any(a["attempted"] in ("submit_attempt", "grade") for a in attempts),
               "no_mastery_updates_from_assessment": s.store.mastery_source is None and not writes}
    rec.jsonl("assessment_audit.jsonl", {"summary": summary})
    rec.write_json("reports/assessment_verification.json", summary)
    rec.check("assessment engine never executed (no rows, no writes)", not writes and db.get("assessment.session") == 0,
              {"db": db, "writes": len(writes), "refused": len(attempts)})


# ====================================================================================== main
def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="simulation.run")
    ap.add_argument("--run-id")
    ap.add_argument("--model", default=None, help=f"default {DEFAULT_MODEL}; with --provider velona: openai/gpt-4o")
    ap.add_argument("--provider", choices=["openrouter", "velona"], default="openrouter")
    ap.add_argument("--quick", action="store_true", help="fewer turns and scenarios")
    ap.add_argument("--until", help="stop after this phase (e.g. build_stack: a smoke run that writes nothing)")
    ap.add_argument("--continue-from", help="SIM_ID of a run that already onboarded S1: skip onboarding, reuse the "
                                            "persisted S1 (a returning student) and start the clock where it ended")
    a = ap.parse_args(argv)
    sim_id = a.run_id or f"SIM_{datetime.now():%Y%m%d_%H%M%S}"
    run_dir = ROOT / "simulation_runs" / sim_id
    if run_dir.exists():
        print(f"{run_dir} exists; runs are never overwritten. Pick another --run-id.")
        return 2
    run_dir.mkdir(parents=True)
    sys.path.insert(0, str(ROOT))
    env_info = configure_env(a.model or ("openai/gpt-5.4" if a.provider == "velona" else DEFAULT_MODEL), a.provider)

    from .hooks import install_db_trace
    from .recorder import Recorder, now_wall
    s = S()
    s.run_dir = run_dir
    s.continuing = a.continue_from
    start = datetime.now(IST).replace(microsecond=0)
    if a.continue_from:
        prev = json.loads((ROOT / "simulation_runs" / a.continue_from / "metadata.json").read_text(encoding="utf-8"))
        start = max(start, datetime.fromisoformat(prev["sim_clock_end"]) + timedelta(hours=1))
    s.clock = SimClock(start)
    s.rec = rec = Recorder(run_dir, sim_id, s.clock)
    s.rec.redact.refresh()
    s.onb_state = None
    started = now_wall()
    rec.write_json("metadata.json", {"simulation_id": sim_id, "status": "running", "started_at": started,
                                     "sim_clock_start": s.clock().isoformat(), "argv": argv or sys.argv[1:],
                                     "python": sys.version.split()[0], "repo": str(ROOT)})
    rec.write_json("config_snapshot.json", config_snapshot(env_info))
    from . import profile_s1 as P
    rec.write_json("student_profile.json", {"supplied": P.SUPPLIED, "provenance": P.PROVENANCE,
                                            "bsbe_template_used": P.BSBE_TEMPLATE, "che_template_diff": P.CHE_TEMPLATE_DIFF,
                                            "terms": P.TERMS, "unknown_slots": P.UNKNOWN_SLOTS})
    install_db_trace(rec)

    phases = [
        ("preflight", lambda: preflight(s)),
        ("build_stack", lambda: build_stack(s)),
        ("initial_state", lambda: rec.snapshot("initial_state", {"s1_existing": (getattr(s, "pre", {}) or {}).get(
            "s1_existing"), "supplied_profile": P.SUPPLIED})),
    ]
    if a.continue_from:
        phases.append(("load_returning_student", lambda: load_returning(s, a.continue_from)))
    else:
        phases += [("onboarding_failures", lambda: onboarding_failures(s)),
                   ("onboarding_main", lambda: onboarding_main(s))]
    phases += [
        ("onboarding_validate", lambda: onboarding_validate(s)),
        ("retrieval", lambda: retrieval_phase(s)),
        ("recommendation_initial", lambda: recommend_phase(s, "initial")),
        ("calendar_initial", lambda: calendar_phase(s, "initial")),
        ("conversation", lambda: conversation_phase(s, a.quick)),
        ("recommendation_after_conversation", lambda: recommend_phase(s, "after_conversation")),
        ("replanning", lambda: replan_phase(s, a.quick)),
        ("recommendation_final", lambda: recommend_phase(s, "final")),
        ("calendar_final", lambda: calendar_phase(s, "final")),
        ("roadmaps", lambda: roadmap_phase(s)),
        ("assessment_audit", lambda: assessment_audit(s)),
        ("final_state", lambda: rec.snapshot("final_state", state_view(s), final=True)),
    ]
    status = "completed"
    for name, fn in phases:
        rec.phase = name
        rec.write_json("metadata.json", {"simulation_id": sim_id, "status": "running", "started_at": started,
                                         "current_phase": name, "sim_clock": s.clock().isoformat()})
        t0 = time.perf_counter()
        try:
            fn()
            rec.jsonl("phases.jsonl", {"phase": name, "status": "ok", "s": round(time.perf_counter() - t0, 1)})
        except Exception as e:  # noqa: BLE001  record and carry on
            status = "completed_with_errors"
            err = rec.error(component=f"phase {name}", category="harness/phase", severity="high",
                            message=f"{type(e).__name__}: {e}", exc=e, operation=name)
            rec.jsonl("phases.jsonl", {"phase": name, "status": "error", "error_id": err,
                                       "s": round(time.perf_counter() - t0, 1)})
            print(f"[{name}] ERROR {type(e).__name__}: {e}")
            traceback.print_exc()
            if name in ("preflight", "build_stack") and not hasattr(s, "orc"):
                status = "aborted"
                break
        print(f"[{name}] done in {time.perf_counter() - t0:.1f}s", flush=True)
        if a.until and name == a.until:
            status = f"stopped after {name} (--until)"
            break
    ended = now_wall()
    rec.write_json("metadata.json", {"simulation_id": sim_id, "status": status, "started_at": started,
                                     "ended_at": ended, "sim_clock_end": s.clock().isoformat(),
                                     "llm_model": os.environ.get("LLM_MODEL"), "counters": rec.counters})
    from .report import build_reports
    try:
        build_reports(run_dir)
    except Exception as e:  # noqa: BLE001
        rec.error(component="report", message=f"{type(e).__name__}: {e}", exc=e, category="logging and checkpointing")
        traceback.print_exc()
    print(f"simulation {sim_id}: {status}; run directory {run_dir}")
    return 0 if status != "aborted" else 1


if __name__ == "__main__":
    raise SystemExit(main())
