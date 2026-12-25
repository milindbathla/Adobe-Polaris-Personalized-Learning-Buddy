"""knowledge.answer: the chat agent's way into the knowledge-base retrieval (orchestrator/retrieval, D110-D117).

chat_agent reaches everything through this gateway (chat_agent_plan.md section 2). The retrieval package is used
as it is: this module only builds its inputs (the student context, the engine KB view its rule lookup reads) and
returns its result as plain fields. Read-only: nothing is written, so the chat agent never turns it into a card.

Off with AGENT_ENABLE_KNOWLEDGE=0. Built on first use; when the database or its views are not there, the tool
answers RETRIEVAL_UNAVAILABLE instead of failing the gateway.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
from datetime import datetime
from typing import Any, Optional

from .registry import Tool, ToolError, ToolRegistry, obj

log = logging.getLogger(__name__)

S = {"type": "string"}
SID = {"type": "string", "description": "student id (letters, digits, _ . : -)"}
NOW = {"type": "string", "description": "ISO-8601 datetime used as 'now' (default: server time)"}
STRS = {"type": "array", "items": S}
ASK_TYPES = ["CAREER_INFO", "COMPARE", "DEADLINE", "DESCRIBE", "ELECTIVES", "ELIGIBILITY", "EXPLORE", "FACULTY", "GAP",
             "MATERIAL", "PATH", "RELATION_PATH", "REMAINING", "REQUIRES", "RESOURCES", "ROLE_INFO", "RULE",
             "SKILL_HOURS", "SLOT", "TEACHES", "WHEN", "WHERE_TAUGHT", "WHO_TEACHES"]


def _rule_topics() -> list[str]:
    from orchestrator.retrieval.tools import RULE_TOPICS
    return list(RULE_TOPICS)


class RetrievalKB:
    """What the retrieval's rule lookup reads from the engine KB (``ug_rules``, ``ug_parameters``)."""

    def __init__(self) -> None:
        self.ug_rules: dict[str, Any] = {}
        try:
            from recommendation_system.src.rulebook import cached_rulebook
            rb = cached_rulebook()
            self.ug_rules = {r.id: r for r in rb.rules}
            self.ug_parameters = rb.parameters
        except Exception:  # noqa: BLE001  no rulebook: rule questions fall back to "I don't have that"
            self.ug_parameters = {}


def elective_topic(subjects: list[str]) -> Optional[str]:
    """The subjects of an elective question, as the model passed them ("machine learning"); either may match."""
    return " | ".join(x.strip() for x in subjects if x.strip()) or None


SLOT_NAME = {"DE": "department elective", "OE": "open elective"}
SLOT_NAMES = {"DE": "a department elective", "OE": "an open elective", "DC": "a department core course",
              "DC_ALT": "one of the department core options", "IC": "an institute core course",
              "ESO": "an engineering science option", "HSS": "a humanities (HSS) course", "SCHEME": "a scheme course"}


def elective_facts(res: dict[str, Any]) -> list[dict[str, Any]]:
    facts = []
    for slot, grp in res["groups"].items():
        left = grp.get("credits_left")
        head = f"You have {left} {SLOT_NAME[slot]} credits left to fill." if left is not None else ""
        if not grp["courses"]:
            facts.append({"text": f"{head} No {SLOT_NAME[slot]} matches this request in the catalogue.".strip(),
                          "ref": None, "type": "slot", "flags": [], "personal": None, "source": "recommender",
                          "url": None})
            continue
        for i, c in enumerate(grp["courses"]):
            art = "a" if slot == "DE" else "an"
            bits = [f"{c['code']} {c['title'].strip()} counts as {art} {SLOT_NAME[slot]} ({slot}) for you, "
                    f"{c['credits']} credits, offered {'/'.join(c['offered_in']) or 'not listed'} semesters"]
            if res.get("topic") and c["teaches"]:
                bits.append("covers " + ", ".join(c["teaches"][:3]))
            if c["builds"]:
                bits.append("closes your goal gap in " + ", ".join(c["builds"][:3]))
            elif not res.get("topic") and c["teaches"]:
                bits.append("covers " + ", ".join(c["teaches"][:3]))
            bits.append("you can take it now" if c["eligible"] else
                        "prerequisites still missing: " + ", ".join(c["missing_prereqs"] or ["see catalogue"]))
            if c.get("in_plan_term"):
                bits.append(f"already in your plan for {c['in_plan_term']}")
            facts.append({"text": (head + " " if i == 0 and head else "") + "; ".join(bits) + ".",
                          "ref": c["code"], "type": "course", "flags": [] if c["eligible"] else ["NOT_ELIGIBLE"],
                          "personal": None, "source": "recommender", "url": None})
    return facts


SQL_HOW = ("Write one PostgreSQL SELECT for knowledge.sql over the views above only, with their schema "
           "(kb.v_course_card, student.my_profile). student.my_* views already hold only this student's rows. "
           "When the student names a subject in their own words, pass search={text, kind} in the same call and join "
           "the matches(id, name, score, rank) table it gives your query, ordered by rank. "
           "Filter only on what the question asks: a question about courses, skills or people in general is not "
           "limited to the student's programme or term. When it is about the student's own semester ('next "
           "semester', 'this term'), take programme_id, semester and term from the state card (or the student "
           "facts of knowledge.schema) and never work one out yourself. Read the column notes: they say what a value means. Before filtering on a text "
           "value, call knowledge.schema with views=[...] to see the values a column really holds. Return names, not "
           "ids: join kb.v_skill for a skill_id, kb.v_course_card for a code. Text matching: ILIKE '%word%' on title "
           "and on description columns. jsonb: ->, ->> and jsonb_array_elements. At most 300 rows come back. If the "
           "query errors or returns nothing, read the message, fix the query and try again.")


SEARCH_KINDS_PUBLIC = ("course", "skill", "topic", "goal", "career", "track", "resource", "opportunity")


def _db_message(e: Exception) -> str:
    """The database's own words (primary message and hint), or a timeout said plainly."""
    diag = getattr(e, "diag", None)
    if type(e).__name__ == "QueryCanceled":
        return "the query took too long (statement timeout): read fewer rows or drop a costly join"
    msg = getattr(diag, "message_primary", None) or str(e).splitlines()[0]
    hint = getattr(diag, "message_hint", None)
    return f"{msg}" + (f" (hint: {hint})" if hint else "")


class KnowledgeBridge:
    """Builds the retrieval on first use and the student context per call, from the recommendation service."""

    # One retrieval per process, shared by every registry built in it: the database pool, the rulebook and the
    # ~31k lecture vectors are loaded once (tests build many registries; one copy each ran out of memory).
    _shared: dict[str, Any] = {"retrieval": None, "error": None}
    _shared_lock = threading.Lock()

    def __init__(self, recommendation: Any, workbook: Any = None):
        self.rec = recommendation
        self.wb = workbook
        self._retrieval: Any = None   # set directly in tests; otherwise the process-wide one is used
        self._error: Optional[str] = None

    def retrieval(self) -> Any:
        if self._retrieval is not None or self._error is not None:
            if self._retrieval is None:
                raise ToolError("RETRIEVAL_UNAVAILABLE", f"knowledge search is not available here ({self._error})")
            return self._retrieval
        sh = KnowledgeBridge._shared
        with KnowledgeBridge._shared_lock:
            if sh["retrieval"] is None and sh["error"] is None:
                try:
                    from orchestrator.retrieval.service import Retrieval
                    r = Retrieval.from_env(RetrievalKB())
                    self._configure_hybrid(r)
                    sh["retrieval"] = r
                except Exception as e:  # noqa: BLE001  no database, no views: say so per call
                    sh["error"] = f"{type(e).__name__}: {str(e)[:200]}"
        if sh["retrieval"] is None:
            raise ToolError("RETRIEVAL_UNAVAILABLE", f"knowledge search is not available here ({sh['error']})")
        return sh["retrieval"]

    @staticmethod
    def _configure_hybrid(r: Any) -> None:
        """Matching by meaning (D84) and the lecture vectors (D110), set up as the orchestrator kernel did before the
        chat-agent merge (_configure_hybrid). Without this the retrieval runs words-only in this process, and the
        first lecture question pays for loading ~31k vectors. No embedder (no key, offline): words-only, as before."""
        from orchestrator.retrieval import fusion, hybrid
        if not (r.embedder and r.model):
            hybrid.configure(None)
            return
        bank = hybrid.VectorBank(lambda sql, params: r.reader.bulk(sql, params), str(r.model))
        hybrid.configure(hybrid.Hybrid(hybrid.QueryEmbedder(r.embedder, str(r.model)), bank))
        fusion.warm(r.reader, str(r.model))  # loads in its own thread and connection

    _warm_started = False

    def start(self) -> None:
        """Build the retrieval in the background when the gateway starts, so the first question is not the slow one.
        Once per process."""
        with KnowledgeBridge._shared_lock:
            if KnowledgeBridge._warm_started:
                return
            KnowledgeBridge._warm_started = True
        threading.Thread(target=self._safe_build, name="knowledge-warm", daemon=True).start()

    def _safe_build(self) -> None:
        try:
            self.retrieval()
        except ToolError:
            return  # reported per call as RETRIEVAL_UNAVAILABLE
        try:  # knowledge.search's vectors: the first search of a kind otherwise waits 8-12 s for them
            from orchestrator.retrieval.text_sql import SEARCH_KINDS
            s = self._search()
            if s.model:
                for etype, _ in SEARCH_KINDS.values():
                    s._vectors(etype)
        except Exception as e:  # noqa: BLE001  a search then loads its kind on first use
            log.info("knowledge.search warm-up skipped: %s", type(e).__name__)

    def context(self, sid: str) -> Any:
        """The retrieval's StudentContext, built the way the orchestrator kernel built it before the merge
        (programme, record, plan terms, pins, mastery, goals). Interests come from the caller (memory)."""
        from orchestrator.retrieval.models import StudentContext

        st = self.rec._student(sid)
        p = st.profile
        plan = st.plans.current()
        plan_terms = {c.code: t.term for t in (plan.semester_plan.terms if plan and plan.semester_plan else [])
                      for c in t.courses}
        skills = (st.mastery.model_dump().get("skills") or {})
        prog = str(getattr(p, "programme_id", "") or "")
        return StudentContext(
            student_id=sid, programme_id=prog or None, dept=prog.split("_")[-1] if "_" in prog else None,
            cpi=getattr(p, "cpi", None) or None, current_term=getattr(p, "current_term", None),
            completed=[c.code for c in getattr(p, "completed_courses", [])],
            current=list(getattr(p, "current_courses", []) or []),
            backlogs=[b.code for b in getattr(p, "backlogs", [])],
            plan_terms=plan_terms,
            pins={x.get("code") if isinstance(x, dict) else x.code: x.get("term") if isinstance(x, dict) else x.term
                  for x in (getattr(p, "pinned_courses", None) or [])},
            mastery={k: float(v.get("p_mastery") or 0) for k, v in skills.items()},
            goal_refs=[g.profile_ref for g in st.goals.current()],
            remaining_slot_credits=dict(getattr(p, "remaining_slot_credits", {}) or {}))

    def electives(self, sid: str, slot: Optional[str], subjects: list[str], now: Optional[str]) -> dict[str, Any]:
        """Elective questions, answered from the recommender: goal-aligned courses grouped by the slot each fills
        for this student (an own-department course is a department elective, another department's an open one)."""
        topic = elective_topic(subjects)
        res = self.rec.elective_options(sid, slot=slot, topic=topic, limit=4, now=now)
        note = None
        if topic and not any(g["courses"] for g in res["groups"].values()):
            note = f"Nothing in the catalogue matched '{topic}'; these are the electives that fit your goals."
            res = self.rec.elective_options(sid, slot=slot, topic=None, limit=4, now=now)
            topic = None
        facts = elective_facts(res)
        lead = ("Electives for you, by the slot each fills: an own-department course counts as a department elective "
                "(DE), another department's as an open elective (OE). Ranked by how much of your goal gap each closes"
                + (f", about {topic}" if topic else "") + ".")
        return {"ask_type": "ELECTIVES", "plan": "recommender.elective_options", "lead": lead + (f" {note}" if note else ""),
                "facts": facts, "truncated": any(g["total_matches"] > len(g["courses"]) for g in res["groups"].values()),
                "empty": None if facts else "NO_MATCH", "empty_text": None,
                "backed": True, "general_ok": False}

    def answer(self, a: dict[str, Any]) -> dict[str, Any]:
        question = str(a.get("question") or "").strip()
        if not question:
            raise ToolError("INVALID_ARGUMENTS", "question is empty")
        if a.get("ask_type") and a["ask_type"] not in ASK_TYPES:
            raise ToolError("INVALID_ARGUMENTS", f"unknown ask_type {a['ask_type']!r}")
        courses = [str(x) for x in a.get("courses") or []][:6]
        if a.get("ask_type") == "ELECTIVES" and not courses:
            return self.electives(a["student_id"], a.get("slot") or None, [str(x) for x in a.get("subjects") or []][:4],
                                  a.get("now"))
        r = self.retrieval()
        ctx = self.context(a["student_id"])
        now = datetime.fromisoformat(a["now"]) if a.get("now") else None
        turn_text = str(a.get("turn_text") or "").strip()[:1000] or None
        res = r.answer(ctx, question[:500], ask_type=a.get("ask_type") or None,
                       subject_texts=[str(x) for x in a.get("subjects") or []][:4],
                       interests=[str(x) for x in a.get("interests") or []][:8], now=now,
                       turn_text=turn_text, rule_topic=a.get("rule_topic") or None,
                       department=a.get("department") or None, topic=a.get("topic") or None,
                       parity=a.get("parity") or None, kind=a.get("kind") or None,
                       explain=bool(a.get("explain")), provider=a.get("provider") or None,
                       video=bool(a.get("video")), scope=a.get("scope") or None)
        out: dict[str, Any] = {
            "ask_type": res.ask_type, "plan": res.plan_id, "lead": res.lead,
            "facts": [{"text": c.text, "ref": c.entity_ref, "type": c.entity_type, "flags": c.flags,
                       "personal": c.personal.model_dump(exclude_none=True) if c.personal else None,
                       "source": c.source.get("source_type") or c.source.get("source") or None,
                       "url": c.source.get("source_url") or c.fields.get("url") or None} for c in res.cards],
            "truncated": res.truncated, "empty": res.empty_reason, "empty_text": res.empty_text}
        if res.ambiguous is not None:
            opts = res.ambiguous.candidates[:5]
            out["ambiguous"] = {"text": res.ambiguous.text,
                                "options": [{"label": c.label, "ref": c.entity_ref, "type": c.entity_type}
                                            for c in opts]}
        # Your decision, made by code: "backed" = the database answered (facts or a which-one question). Not backed:
        # a general question may get a general explanation labelled as such; a database-specific one may not.
        # Not backed means the data is missing (NOT_IN_KB, NO_MATCH, NOT_INGESTED_YET), never "not a knowledge
        # question" (OUT_OF_SCOPE) or the database asking the student for input ("What do you enjoy doing...?").
        asks_student = (res.empty_text or "").rstrip().endswith("?")
        out["backed"] = bool(out["facts"]) or res.ambiguous is not None or asks_student or \
            res.empty_reason not in ("NOT_IN_KB", "NO_MATCH", "NOT_INGESTED_YET")
        if res.ask_type == "MATERIAL" and self.wb is not None:  # lecture material is searched together with their own notes
            from orchestrator.retrieval.fusion import content_words
            for n in self.wb.search_notes(a["student_id"], content_words(question))["notes"]:
                out["facts"].append({"text": f"Your note \"{n['title']}\": {n['excerpt']}", "ref": n["note_id"], "type": "NOTE",
                                     "flags": [], "personal": None, "source": "your notes", "url": None})
                out["backed"] = True
        out["general_ok"] = not out["backed"] and bool(a.get("general"))
        if courses and a.get("ask_type") in ("ELECTIVES", "SLOT"):
            self._add_slots(out, a["student_id"], courses)
        return out

    # ------------------------------------------------------------------ text-to-SQL (orchestrator/retrieval/text_sql.py)
    def _schema(self) -> Any:
        from orchestrator.retrieval.text_sql import Schema
        r = self.retrieval()
        with KnowledgeBridge._shared_lock:
            s = KnowledgeBridge._shared.get("schema")
            if s is None or s.reader is not r.reader:
                s = KnowledgeBridge._shared["schema"] = Schema(r.reader)
        return s

    def _search(self) -> Any:
        from orchestrator.retrieval.text_sql import Search
        r = self.retrieval()  # also sets up the query embedder (hybrid.configure)
        with KnowledgeBridge._shared_lock:
            s = KnowledgeBridge._shared.get("search")
            if s is None or s.reader is not r.reader:
                s = KnowledgeBridge._shared["search"] = Search(r.reader, r.model)
        return s

    def search(self, a: dict[str, Any]) -> dict[str, Any]:
        from orchestrator.retrieval.text_sql import SQLRefused
        s = self._search()
        try:
            return s.find(str(a.get("text") or ""), str(a.get("kind") or ""), int(a.get("limit") or 15))
        except SQLRefused as e:
            raise ToolError("INVALID_ARGUMENTS", str(e)) from e

    def student_facts(self, sid: str) -> dict[str, Any]:
        """What a query filters on for this student, worked out by code: the model never guesses the next term."""
        from recommendation_system.src.terms import next_term, parse_term
        p = self.rec._student(sid).profile
        term, year = getattr(p, "current_term", None), getattr(p, "current_year", None)
        out: dict[str, Any] = {"student_id": sid, "programme_id": getattr(p, "programme_id", None),
                               "current_year": year, "current_term": term}
        if term:
            out["next_term"] = next_term(term)
            if year:
                sem = (int(year) - 1) * 2 + (2 if parse_term(term)[1] == "EVEN" else 1)
                out["current_semester"], out["next_semester"] = sem, sem + 1
        return out

    def schema(self, a: dict[str, Any]) -> dict[str, Any]:
        from orchestrator.retrieval.text_sql import SQLRefused
        sch, sid = self._schema(), a["student_id"]
        names = [str(x) for x in a.get("views") or []][:4]
        try:
            views = "\n\n".join(sch.detail(n, sid) for n in names) if names else sch.index()
        except SQLRefused as e:
            raise ToolError("INVALID_ARGUMENTS", str(e)) from e
        return {"student": self.student_facts(sid), "views": views, "how": SQL_HOW}

    def sql(self, a: dict[str, Any]) -> dict[str, Any]:
        from orchestrator.retrieval.text_sql import SQLRefused, check_sql, facts, views_read, with_matches
        sch, sid = self._schema(), a["student_id"]
        raw, found = str(a.get("sql") or ""), None
        try:
            if isinstance(a.get("search"), dict):  # the search and the query in one call (one model step)
                se = a["search"]
                found = self._search().find(str(se.get("text") or ""), str(se.get("kind") or ""),
                                            int(se.get("limit") or 40))
                raw = with_matches(raw, found["matches"])
            q = check_sql(raw, set(sch.views()))
        except SQLRefused as e:
            raise ToolError("SQL_REFUSED", str(e)) from e
        try:
            cols, rows, more = sch.reader.scoped_rows(q, sid)
        except Exception as e:  # noqa: BLE001  the database's own message, for the model to fix the query
            raise ToolError("SQL_FAILED", _db_message(e)) from e
        fs = facts(cols, rows, views_read(q))
        total = f"{len(rows)}{'+' if more else ''}"
        return {"ask_type": "SQL", "plan": "text_sql", "sql": q, "columns": cols, "facts": fs,
                "row_count": total, "truncated": {"shown": len(fs), "total": total} if more or len(rows) > len(fs) else None,
                "empty": None if rows else "NO_ROWS",
                "empty_text": None if rows else "Nothing in the database matches that.",
                "backed": bool(rows), "general_ok": False,
                **({"search": {"kind": found["kind"], "matches": len(found["matches"]),
                               "meaning_search": found["meaning_search"]}} if found else {})}

    def _add_slots(self, out: dict[str, Any], sid: str, codes: list[str]) -> None:
        """"Is CHE657 a department elective for me?": the retrieval knows the course, the recommender knows which
        slot it fills for this student (D137). Added as a fact; the answer is then backed."""
        if not codes or not hasattr(self.rec, "course_slots"):
            return
        for code, c in self.rec.course_slots(sid, codes)["courses"].items():
            if not c:
                continue
            name = SLOT_NAMES.get(c["slot"], c["slot"])
            out["facts"].insert(0, {"text": f"For you, {c['code']} {c['title'].strip()} ({c['dept']}) counts as "
                                            f"{name} ({c['slot']}).", "ref": c["code"], "type": "course",
                                    "flags": [], "personal": None, "source": "recommender", "url": None})
            out["backed"], out["general_ok"] = True, False


def register_knowledge(reg: ToolRegistry, recommendation: Any, workbook: Any = None) -> None:
    bridge = KnowledgeBridge(recommendation, workbook)
    # warm at server start; not under pytest, whose registries must not reach the .env database in the background
    if os.getenv("AGENT_KNOWLEDGE_WARM", "1") != "0" and "pytest" not in sys.modules:
        bridge.start()
    reg.add(Tool(
        "knowledge.answer",
        "Answer a question from the knowledge base: what a course, skill, topic, goal, career or role is; which "
        "courses teach a skill (WHO_TEACHES); where a topic is taught; prerequisites, offerings and eligibility; "
        "academic rules; careers that fit the student; how two things are related; lecture material that explains a "
        "concept (MATERIAL, with why/how reasoning notes); lecture-video hours for a skill (the student's own study hours left come from recommendation.get_skill_progress). Every fact comes back as a line "
        "with its source; use those lines and nothing else. Read-only.",
        obj({"student_id": SID, "question": S,
             "subjects": {**STRS, "description": "the things the question is about, as the student named them "
                          "(e.g. ['machine learning']); optional"},
             "ask_type": {"type": "string", "enum": ASK_TYPES,
                          "description": "what kind of answer is wanted; you choose it from the question (left out: "
                                         "DESCRIBE). WHO_TEACHES: which courses teach X. TEACHES: what a course or "
                                         "track teaches. REQUIRES: what a goal or course needs. WHEN: when a course "
                                         "runs. ELIGIBILITY: can I take it, prerequisites. RULE: academic rules. "
                                         "ELECTIVES: DE/OE options for this student. SLOT: what slot a named course "
                                         "counts as for them. EXPLORE: careers that fit. COMPARE, GAP, PATH, "
                                         "DEADLINE, RESOURCES, MATERIAL (lecture material), FACULTY (professors, "
                                         "research), DESCRIBE (what is X)."},
             "rule_topic": {"type": "string", "enum": _rule_topics(),
                            "description": "RULE questions only: the academic-rule topic the question is about, "
                                           "when one fits (max_credits, failed_or_repeat, minor, exchange, ...)"},
             "department": {"type": "string",
                            "description": "FACULTY only: the department the question names, as its unit code (CSE, "
                                           "CHE, ME, ...) or exact unit name; leave out when none is named"},
             "topic": {"type": "string",
                       "description": "FACULTY only: the research topic as a few keywords (\"cryptography\", "
                                      "\"machine learning\"), without filler words; leave out to get an overview. "
                                      "Which instructor teaches a course is not in the data: say so, do not search"},
             "parity": {"type": "string", "enum": ["ODD", "EVEN"],
                        "description": "WHEN / offerings: which semester parity the question is about (\"next semester\" "
                                       "is the parity after the student's current term); leave out when none"},
             "kind": {"type": "string", "enum": ["hackathon", "competition", "internship", "club", "project"],
                      "description": "opportunities only: the kind of opportunity asked about; leave out for all"},
             "explain": {"type": "boolean",
                         "description": "true when the student asks why or how something works, or to explain a "
                                        "concept: the answer then adds the reviewed teaching notes of the lectures"},
             "provider": {"type": "string", "enum": ["nptel", "ocw", "mit", "youtube", "coursera", "swayam"],
                          "description": "RESOURCES / MATERIAL: the provider the student named; leave out when none"},
             "video": {"type": "boolean",
                       "description": "RESOURCES / MATERIAL: true when the student asked for videos or lectures"},
             "scope": {"type": "string", "enum": ["week", "month", "sem", "semester", "term", "year"],
                       "description": "DEADLINE: the period the student asked about (\"this month\" = month); leave "
                                      "out when none"},
             "slot": {"type": "string", "enum": ["DE", "OE"],
                      "description": "ELECTIVES only: DE for department electives, OE for open electives; leave "
                                     "out for both"},
             "courses": {**STRS, "description": "course codes the question names (e.g. ['CHE657']); with ELECTIVES "
                         "or SLOT they get the slot each fills for this student"},
             "general": {"type": "boolean",
                         "description": "true when the question asks what something is or how it works and names no "
                                        "course, rule, date, credit or part of the student's record: if the "
                                        "database has nothing, a labelled general explanation is then allowed"},
             "interests": {**STRS, "description": "the student's interests from memory (recall_memory), for "
                           "career suggestions; optional"},
             "turn_text": {"type": "string", "description": "set by the server: the student's own message"},
             "now": NOW}, ["student_id", "question"]),
        bridge.answer, tags=["knowledge"]))
    reg.add(Tool(
        "knowledge.schema",
        "What the knowledge-base database holds, for writing a knowledge.sql query: every view you may read with what "
        "a row is and its columns, plus this student's programme, current and next term and semester. With views=[...] "
        "(up to 4): the values each column of those views really holds. Read-only.",
        obj({"student_id": SID,
             "views": {**STRS, "description": "views to describe in full (e.g. ['kb.v_semester_course']); leave out "
                                              "for the list of all views"}}, ["student_id"]),
        bridge.schema, tags=["knowledge"]))
    reg.add(Tool(
        "knowledge.search",
        "Find items by what a phrase means, not only its exact words: the best-matching courses, skills, topics, "
        "goals, careers, tracks, resources or opportunities for a phrase such as 'machine learning' or 'data "
        "structures and algorithms', ranked. Returns ids with names and the column they join on; then use the ids "
        "in a knowledge.sql query (WHERE skill_id = ANY(ARRAY[...])) to get details, keeping this order. Use it "
        "whenever the student names a subject in their own words; use plain SQL when they name a code or id. "
        "Read-only.",
        obj({"student_id": SID,
             "text": {"type": "string", "description": "the subject in a few words, without filler"},
             "kind": {"type": "string", "enum": sorted(SEARCH_KINDS_PUBLIC),
                      "description": "what to find: e.g. skill to then find the courses that teach it, resource "
                                     "for study material, course for courses about the subject"},
             "limit": {"type": "integer", "description": "how many matches (default 15, at most 40)"}},
            ["student_id", "text", "kind"]),
        bridge.search, tags=["knowledge"]))
    reg.add(Tool(
        "knowledge.sql",
        "Run one PostgreSQL SELECT you wrote over the views knowledge.schema lists, and get the rows back as fact "
        "lines with their source. For any question about courses, curriculum (compulsory or elective courses of a "
        "semester), skills, topics, goals, careers, tracks, resources, opportunities, faculty or the student's own "
        "record. Refused with the reason if it is not a plain read of those views; a database error comes back with "
        "its message so you can fix the query. Read-only.",
        obj({"student_id": SID, "sql": S,
             "search": {"type": "object", "additionalProperties": False, "required": ["text", "kind"],
                        "properties": {"text": {"type": "string"}, "kind": {"type": "string", "enum": sorted(SEARCH_KINDS_PUBLIC)},
                                       "limit": {"type": "integer"}},
                        "description": "optional: search by meaning first, in the same call. The ranked results "
                                       "are a table matches(id, name, score, rank) your query can join, e.g. "
                                       "JOIN matches m ON m.id = cs.skill_id ... ORDER BY m.rank. Use it when the "
                                       "student names a subject in their own words ('machine learning', 'DSA videos')"},
             "question": {"type": "string", "description": "the student's question, written to stand alone"}},
            ["student_id", "sql"]),
        bridge.sql, tags=["knowledge"]))
