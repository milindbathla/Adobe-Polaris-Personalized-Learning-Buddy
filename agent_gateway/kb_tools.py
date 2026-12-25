"""Adding an institute course (backend/app/ingest/new_course.py, D98) as gateway tools, for the DB viewer's
"Add a course" page and any admin agent:

    kb.course_options        departments, programmes, course skills and terms the form chooses from
    kb.propose_course        topics and a skill per topic, proposed from the syllabus (vectors, then one model call)
    kb.map_topic_skills      the skill each topic builds, chosen by the model among the closest stored skills
    kb.preview_course        every row an add would write, the warnings and the students it affects; nothing saved
    kb.add_course            write it (one transaction, one ingest run); the indexes rebuild in the background
    kb.course_reindex_status how that rebuild went

A draft the service refuses comes back as INVALID_ARGUMENTS with every reason, separated by '; '.
"""
from __future__ import annotations

from typing import Any, Optional

from pydantic import ValidationError

from .registry import Tool, ToolError, ToolRegistry, obj

S = {"type": "string"}
DRAFT = {"type": "object", "description": "the course: code, title, dept, credits, lecture / tutorial / practical / "
         "design, category (DE OE HSS DC IC ESO), required_by [{programme_id, semester}], offered [ODD EVEN SUMMER], "
         "slot, hard_prereqs and soft_prereqs ('CHE212, MTH211 / SDS211'), anti_reqs, earliest_semester, syllabus, "
         "textbooks, topics [{title, skill_id | new_skill, subtopics}]"}


class CourseAdmin:
    """One store for the tools, opened on first use (the gateway may run without a database in tests)."""

    def __init__(self, conninfo: str):
        self.conninfo = conninfo
        self._store: Any = None

    def store(self) -> Any:
        if self._store is None:
            from recommendation_system.src.pg_store import PgStore
            self._store = PgStore(self.conninfo)
        return self._store


def _draft(raw: Any) -> Any:
    from backend.app.ingest.new_course import CourseDraft
    try:
        return CourseDraft.model_validate(raw)
    except ValidationError as e:
        msgs = [f"{'.'.join(str(p) for p in err['loc']) or 'draft'}: {err['msg']}" for err in e.errors()]
        raise ToolError("INVALID_ARGUMENTS", "; ".join(msgs)) from e


def _refused(fn):
    from backend.app.ingest.new_course import DraftError

    def call(*a: Any, **k: Any) -> Any:
        try:
            return fn(*a, **k)
        except DraftError as e:
            raise ToolError("INVALID_ARGUMENTS", "; ".join(e.problems)) from e
    return call


def register_kb_admin(reg: ToolRegistry, conninfo: Optional[str]) -> None:
    if not conninfo:
        return
    from backend.app.ingest import new_course as N

    admin = CourseAdmin(conninfo)
    tag = ["kb_admin"]

    reg.add(Tool("kb.course_options", "What the add-course form chooses from: departments, programmes, course skills "
                 "(with how many courses use each), categories and the latest offering term per parity.", obj({}),
                 lambda a: N.options(admin.store().conn()), tags=tag))
    reg.add(Tool("kb.propose_course", "Propose topics and one skill per topic from a syllabus: headings matched to "
                 "stored course-skill vectors, then one model call (through LiteLLM) only when that is not confident. "
                 "Writes nothing.", obj({"syllabus": S, "title": S}, ["syllabus"]),
                 lambda a: N.propose(admin.store(), a["syllabus"], a.get("title") or ""), slow=True, tags=tag))
    reg.add(Tool("kb.map_topic_skills", "The skill each topic builds: the closest stored course skills (vectors) are "
                 "the candidates and one model call (through LiteLLM) chooses among them or names a new skill; code "
                 "keeps only candidate ids. Without a model the closest vector decides. Writes nothing.",
                 obj({"topics": {"type": "array", "items": {"type": "object"}, "description": "[{title, subtopics}]"},
                      "title": S}, ["topics"]),
                 lambda a: N.map_skills(admin.store(), a["topics"], a.get("title") or ""), slow=True, tags=tag))
    reg.add(Tool("kb.preview_course", "Check a new course and show every row it would write, its warnings and the "
                 "students who would be planned again. Nothing is saved.", obj({"draft": DRAFT}, ["draft"]),
                 _refused(lambda a: N.preview(admin.store(), _draft(a["draft"]))), tags=tag))

    def add(a: dict[str, Any]) -> dict[str, Any]:
        out = N.add(admin.store(), _draft(a["draft"]), reason=a.get("reason") or "", actor=a.get("actor") or "admin")
        N.reindex_in_background(conninfo, out["run"]["run_id"])
        return {**out, "reindex": {"status": "running", "run_id": out["run"]["run_id"]}}

    reg.add(Tool("kb.add_course", "Add the course to every table it belongs in (catalogue, offering, prerequisites, "
                 "planner course, topics, skill map, programmes that now require it) in one transaction, as admin "
                 "data. Returns the run, the affected students and the kb.rebuilt event to announce; the chat and "
                 "onboarding indexes rebuild in the background (kb.course_reindex_status).",
                 obj({"draft": DRAFT, "reason": S, "actor": S}, ["draft", "reason"]), _refused(add), mutates=True,
                 tags=tag))
    reg.add(Tool("kb.course_reindex_status", "How the background index rebuild after kb.add_course went.",
                 obj({"run_id": {"type": "integer"}}, ["run_id"]),
                 lambda a: N.reindex_status(admin.store().conn(), a["run_id"]) or {"status": "unknown"}, tags=tag))
