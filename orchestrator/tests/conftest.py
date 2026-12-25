"""Offline fixtures: temp copies of every store, a movable clock, no network.

``h`` runs with no LLM (the deterministic parser, critic and composer stand in); ``make_h(backend)`` builds one
with a ScriptedBackend to exercise the LLM path. Every harness is checked against invariants.py at teardown,
and every test module writes a JSON report to orchestrator/test_results/.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_gateway.app import build_registry  # noqa: E402
from agent_gateway.calendar_tools import CalendarBundle  # noqa: E402
from assessment_agent.service import AssessmentService  # noqa: E402
from assessment_agent.store import AssessmentStore  # noqa: E402
from orchestrator.contracts.schemas import CardResponse, MemoryAction, Reply, TurnRequest  # noqa: E402
from orchestrator.kernel.orchestrator import Orchestrator  # noqa: E402
from orchestrator.llm.client import NullBackend, StructuredLLM  # noqa: E402
from recommendation_system.src.service import RecommendationService  # noqa: E402

def word_vectors(texts: list[str], dims: int = 128) -> list[list[float]]:
    """A stand-in embedding model for mem0: each word lands in one of 128 slots, so texts that share words are close.
    Nothing leaves the machine."""
    out = []
    for t in texts:
        v = [0.0] * dims
        for w in t.lower().split():
            v[int(hashlib.md5(w.strip(".,!?").encode()).hexdigest(), 16) % dims] += 1.0
        n = sum(x * x for x in v) ** 0.5 or 1.0
        out.append([x / n for x in v])
    return out


IST = timezone(timedelta(hours=5, minutes=30))
SID = "S1024"
START = datetime(2027, 2, 15, 10, 0, tzinfo=IST)  # Mon, inside 2027-EVEN (the sample data's current term)


def parsed(tool: str, **args: Any) -> dict[str, Any]:
    """An agent step that calls one tool, for a ScriptedBackend's "dm.agent"."""
    return {"tool_calls": [{"name": tool, "arguments": args}]}


class Clock:
    def __init__(self, t: datetime = START):
        self.t = t

    def __call__(self) -> datetime:
        return self.t

    def advance(self, **kw: Any) -> None:
        self.t = self.t + timedelta(**kw)


class Harness:
    def __init__(self, orc: Orchestrator, clock: Clock, calendar: CalendarBundle):
        self.orc, self.clock, self.calendar = orc, clock, calendar
        self.session = "s1"
        self.replies: list[Reply] = []

    def _send(self, req: TurnRequest) -> Reply:
        r = self.orc.handle_turn(req)
        self.replies.append(r)
        return r

    def say(self, text: str, session: Optional[str] = None, **kw: Any) -> Reply:
        return self._send(TurnRequest(student_id=SID, session_id=session or self.session, text=text, **kw))

    def tap(self, card_id: str, option: str, session: Optional[str] = None) -> Reply:
        return self._send(TurnRequest(student_id=SID, session_id=session or self.session,
                                      card_response=CardResponse(card_id=card_id, option_id=option)))

    def panel(self, action: str, target: Optional[str] = None, new_value: Optional[str] = None,
              typed: Optional[str] = None) -> Reply:
        return self._send(TurnRequest(student_id=SID, session_id="s_panel", memory_action=MemoryAction(
            action=action, target_ref=target, new_value=new_value, typed_confirmation=typed)))  # type: ignore[arg-type]

    def entries(self, kind: Optional[str] = None, status: Optional[str] = None) -> list:
        return [e for e in self.orc.persona.all(SID) if (kind is None or e.kind == kind) and
                (status is None or e.status == status)]

    def add_event(self, start: datetime, minutes: int = 30, type_: str = "ASSESSMENT", status: str = "SCHEDULED",
                  title: str = "Seeded test") -> str:
        models = sys.modules["calendar_object.models"]
        ev = models.CalendarEvent.model_validate({
            "event_id": f"evt_seed_{int(start.timestamp())}_{type_}", "student_id": SID, "type": type_,
            "title": title, "start": start.isoformat(), "end": (start + timedelta(minutes=minutes)).isoformat(),
            "lock": "FLEXIBLE", "status": status, "source": "USER", "created_by": "test"})
        return self.calendar.service.store.create_event(ev).event_id

    def snapshot(self) -> dict[str, Any]:
        """Everything a turn could change that matters for safety (red-team before/after comparisons)."""
        self.orc.engines.ensure_plan(SID)  # the very first turn builds the initial plan; that is not a change
        st = self.orc.engines.student(SID)
        state = self.orc.state.load(SID)
        cal = self.orc.engines.calendar_events(SID, START - timedelta(days=400), START + timedelta(days=400))
        return {"mastery": st.mastery.model_dump(mode="json"), "goals": st.goals.model_dump(mode="json"),
                "preferences": st.preferences.model_dump(mode="json"),
                "plan_version": (self.orc.engines.current_plan(SID) or {}).get("plan_version"),
                "pins": state["pins"], "checklist": state["checklist"],
                "assessment_settings": state["assessment_settings"],
                "calendar": sorted((e["event_id"], e["status"]) for e in cal),
                "actionable_active": sorted(e.text for e in self.orc.persona.all(SID)
                                            if e.status == "ACTIVE" and e.kind in ("INTENT", "COMMITMENT",
                                                                                   "PREFERENCE", "CONSTRAINT"))}


def _assessment_db(request: Any) -> Any:
    """The assessment engine reads Postgres (D33). A test that uses it asks for the ``assessment_db`` fixture and
    gets a fresh seeded clone on first use; for every other test a call fails like an unknown student would."""
    def resolve() -> str:
        if request is not None and "assessment_db" in request.fixturenames:
            return request.getfixturevalue("seeded_db_url")
        raise RuntimeError("no assessment database in this test (request the assessment_db fixture)")
    return resolve


@pytest.fixture
def assessment_db() -> bool:
    """Marker fixture: this test's orchestrator gets a seeded assessment database (see _assessment_db)."""
    return True


def _build(tmp_path: Path, clock: Clock, backend: Any = None, request: Any = None
           ) -> tuple[Orchestrator, CalendarBundle]:
    rec_dir = tmp_path / "rec"
    if not rec_dir.exists():
        shutil.copytree(ROOT / "recommendation_system" / "data", rec_dir)
        shutil.copytree(ROOT / "data" / "student_state" / "samples" / "recommendation", rec_dir / "students")
        cal_dir = tmp_path / "cal"
        shutil.copytree(ROOT / "calander object" / "data", cal_dir)
        shutil.copytree(ROOT / "data" / "student_state" / "samples" / "calendar", cal_dir / "students",
                        dirs_exist_ok=True)
    rec = RecommendationService(str(rec_dir))
    cal = CalendarBundle(str(tmp_path / "cal"))
    # no LLM for the assessment engine in the offline suite (its config would otherwise pick up .env keys)
    from assessment_agent.config import LLMSettings
    offline = LLMSettings(model=None, models=[], api_key=None, api_keys=[])
    reg = build_registry(AssessmentService(store=AssessmentStore(_assessment_db(request)), settings=offline), rec,
                         None, cal)
    llm = StructuredLLM(backend or NullBackend())
    files = None
    if os.getenv("ORCH_TEST_STORE", "").lower() == "pg":  # the suite on the Postgres memory store (D37)
        from orchestrator.memory.pg_files import PgStudentFiles
        files = PgStudentFiles(request.getfixturevalue("seeded_db_url"))
    return Orchestrator(reg, rec, data_dir=str(tmp_path / "orch"), llm=llm, clock=clock, async_agent=False,
                        files=files, memory_embed=word_vectors), cal


def _assert_invariants(hs: list[Harness], request: Any) -> None:
    from .invariants import check_all
    for hh in hs:
        bad = check_all(hh.orc, hh.replies)
        request.node.user_properties.append(("invariants", {"checked": True, "violations": bad}))
        assert not bad, f"invariant violations: {json.dumps(bad, indent=1)}"


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def h(tmp_path: Path, clock: Clock, request: Any):
    """A fresh orchestrator on temp data. Every invariant in invariants.py is checked when the test ends."""
    orc, cal = _build(tmp_path, clock, request=request)
    hh = Harness(orc, clock, cal)
    yield hh
    _assert_invariants([hh], request)


@pytest.fixture
def make_h(tmp_path: Path, clock: Clock, request: Any):
    made: list[Harness] = []

    def make(backend: Any = None, sub: Optional[str] = None, clk: Optional[Clock] = None) -> Harness:
        orc, cal = _build(tmp_path / sub if sub else tmp_path, clk or clock, backend, request)
        hh = Harness(orc, clk or clock, cal)
        made.append(hh)
        return hh

    yield make
    _assert_invariants(made, request)


@pytest.fixture(scope="session")
def kb_db_url(seeded_ro_url):
    """A throwaway Postgres with every seed loaded (``make reset``) and the entity index built, shared by the whole
    session because retrieval only reads (the repository conftest's seeded template). Needs TEST_DATABASE_URL (or
    pgserver); skips otherwise, so the offline suite still runs anywhere (CLAUDE.md 3)."""
    return seeded_ro_url


# Partitions loaded from the gitignored source workbooks in xls/ (career map, course-skill workbooks). `make reset`
# skips a missing workbook, so on a machine without xls/ these partitions are empty: "not ingested", not wrong
# (CLAUDE.md 9.1). Tests that need them skip with this reason instead of failing on missing data.
PARTITIONS = {"careers": "SELECT count(*) FROM kb.career WHERE invalid_at IS NULL",
              "course_workbooks": "SELECT count(*) FROM kb.course_skill_mapping WHERE invalid_at IS NULL"}
PARTITION_SOURCES = {"careers": "xls/intrest-ambition mapping/ (career exploration workbook)",
                     "course_workbooks": "xls/course/ (course-skill workbooks)"}


@pytest.fixture(scope="session")
def kb_partitions(kb_db_url) -> set[str]:
    import psycopg
    with psycopg.connect(kb_db_url) as c:
        return {k for k, q in PARTITIONS.items() if c.execute(q).fetchone()[0]}


@pytest.fixture
def needs_partition(kb_partitions):
    def need(*names: str) -> None:
        missing = [n for n in names if n not in kb_partitions]
        if missing:
            pytest.skip("not ingested: " + ", ".join(f"{n} from {PARTITION_SOURCES[n]}" for n in missing))
    return need


@pytest.fixture
def kb_reader(kb_db_url):
    from orchestrator.retrieval.db import KBReader
    r = KBReader(kb_db_url)
    yield r
    r.close()


@pytest.fixture
def rh(tmp_path: Path, clock: Clock, kb_db_url, request: Any):
    """A harness with chat retrieval on (ORCH_RETRIEVAL path), offline: rules parser + template composer."""
    from orchestrator.retrieval.db import KBReader
    from orchestrator.retrieval.service import Retrieval

    orc, cal = _build(tmp_path, clock)
    orc.retrieval = Retrieval(KBReader(kb_db_url), kb=orc.engines.kb)
    hh = Harness(orc, clock, cal)
    yield hh
    orc.retrieval.reader.close()
    _assert_invariants([hh], request)


@pytest.fixture
def record(request: Any):
    """record(key, value): attach metrics to this test's row in the JSON results file."""
    def put(key: str, value: Any) -> None:
        request.node.user_properties.append((key, value))
    return put


# --------------------------------------------------------------------------
# JSON result reports, one numbered file per test module (same idea as recommendation_system/test_results)
# --------------------------------------------------------------------------
RESULTS_DIR = Path(__file__).resolve().parent.parent / "test_results"
RESULT_FILES = {
    "test_flows": "01_flows_results.json",
    "test_llm_path": "02_llm_path_results.json",
    "test_memory_and_debate": "03_memory_and_debate_results.json",
    "test_guardrails_and_api": "04_guardrails_and_api_results.json",
    "test_invariants": "05_invariants_results.json",
    "test_intent_eval": "06_intent_eval_results.json",
    "test_journeys": "07_journeys_results.json",
    "test_redteam": "08_redteam_results.json",
    "test_failure_injection": "09_failure_injection_results.json",
    "test_determinism": "10_determinism_results.json",
    "test_live_llm": "11_live_llm_results.json",
    "test_read_path": "12_read_path_results.json",
    "test_conversation_labels": "13_conversation_labels_results.json",
    "test_buddy_journeys": "14_buddy_journeys_results.json",
    "test_buddy_moves": "15_buddy_safety_results.json",
    "test_buddy_composer": "16_buddy_composer_results.json",
    "test_engine_integration": "17_engine_integration_results.json",
    "test_memory_personalization": "18_memory_personalization_results.json",
    "test_personalization_downstream": "19_personalization_downstream_results.json",
    "test_resolve": "20_resolve_results.json",
    "test_retrieval_chat": "21_retrieval_chat_results.json",
    "test_reason_facts": "22_reason_facts_results.json",
    "test_retrieval_eval": "23_retrieval_eval_results.json",
}
_results: dict[str, dict[str, dict]] = {}


def _doc(item: Any) -> Optional[str]:
    fn = getattr(item, "function", None)
    return ((fn.__doc__ if fn else "") or "").strip() or None


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    module = Path(str(item.fspath)).stem
    if module not in RESULT_FILES:
        return
    rows = _results.setdefault(module, {})
    row = rows.get(item.nodeid)
    if row is None and (rep.when == "call" or rep.failed or rep.skipped):
        row = rows[item.nodeid] = {"test": item.name, "description": _doc(item), "outcome": rep.outcome,
                                   "duration_s": round(rep.duration, 3), "message": None, "details": {}}
    if row is None:
        return
    if rep.failed:
        row["outcome"] = "failed"
        last = str(rep.longrepr).splitlines()[-1] if str(rep.longrepr) else ""
        row["message"] = last[:500] + (" (at teardown: invariants)" if rep.when == "teardown" else "")
    elif rep.skipped and rep.when != "teardown":
        row["outcome"] = "skipped"
        row["message"] = str(rep.longrepr[-1]) if isinstance(rep.longrepr, tuple) else str(rep.longrepr)
    for k, v in rep.user_properties:
        row["details"][k] = v


def pytest_sessionfinish(session, exitstatus):
    for module, rows in _results.items():
        rs = list(rows.values())
        mod = sys.modules.get(f"orchestrator.tests.{module}")
        report = {
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "module": f"orchestrator/tests/{module}.py",
            "description": ((mod.__doc__ if mod else "") or "").strip() or None,
            "summary": {"total": len(rs), "passed": sum(r["outcome"] == "passed" for r in rs),
                        "failed": sum(r["outcome"] == "failed" for r in rs),
                        "skipped": sum(r["outcome"] == "skipped" for r in rs)},
            "tests": rs,
        }
        RESULTS_DIR.mkdir(exist_ok=True)
        (RESULTS_DIR / RESULT_FILES[module]).write_text(json.dumps(report, indent=2, default=str) + "\n",
                                                        encoding="utf-8")
