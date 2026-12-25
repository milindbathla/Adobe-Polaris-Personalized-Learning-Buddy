"""Re-seed a B.Tech chemical engineering student in semester 5 on the current database and build their plan:
the programme's semester 1-4 core courses passed (self-declared template record), three core courses being taken, one
goal. Used after a database replacement to bring back a student whose records were in the old database (their
calendar, kept in JSON, survives). Everything recorded is synthetic.

    .venv/bin/python scripts/demo/reseed_student.py S5005 track:FIN-02 G_onb_track_FIN_02 CHE311,CHE331,CHE381

Refuses a database that is not on this machine. Run once from the repository root, after the data is loaded:
    .venv/bin/python scripts/demo/add_demo_che_student.py
It is the one data change made on top of the team database dump; web/test-accounts.json signs in as this student.

A semester-5 student in autumn 2026, matching the website's demo date (28 November 2026): the programme's core
courses of semesters 1 to 4 passed, and three core courses plus one elective being taken. The planner accepts
this record; with a fifth course it does not."""
import copy
import json
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

here = Path(__file__).resolve().parent
root = here.parents[1]
sys.path[:0] = [str(root), str(root / "data" / "student_state")]

import psycopg  # noqa: E402

from backend.app.db.database import database_url  # noqa: E402
from seed_to_engines import build  # noqa: E402
from backend.app.seed.recommender import _state  # noqa: E402
from onboarding.commit import remaining_slots  # noqa: E402
from recommendation_system.src.models import Profile, template_semester_for  # noqa: E402
from recommendation_system.src.pg_store import PgStore  # noqa: E402
from recommendation_system.src.service import RecommendationService  # noqa: E402

url = database_url()
host = urlsplit(url).hostname or parse_qs(urlsplit(url).query).get("host", [""])[0]
if not (host in ("localhost", "127.0.0.1") or host.startswith("/")):
    sys.exit("REFUSED: DATABASE_URL is not a database on this machine")

if len(sys.argv) < 5:
    sys.exit(__doc__)
SID, GOAL_REF, GOAL_ID, PID = sys.argv[1], sys.argv[2], sys.argv[3], "BTECH_CHE"
CURRENT = [c.strip().upper() for c in sys.argv[4].split(",") if c.strip()]
NOW = datetime.fromisoformat("2026-11-28T10:40:00+05:30")
store = PgStore(url)
if SID in store.list_students():
    sys.exit(f"{SID} already exists; nothing written")
kb = store.load_kb()

# semester -> term label as the engine writes them (autumn = YYYY-ODD, spring = YYYY-EVEN)
TERM = {1: "2024-ODD", 2: "2025-EVEN", 3: "2025-ODD", 4: "2026-EVEN"}
GRADE = ["A", "B", "B", "A", "C", "B"]
SCORE = {"A": 0.82, "B": 0.68, "C": 0.52}
core = sorted((s, c.code) for c in kb.structure.courses if (s := template_semester_for(c, PID)) in TERM)
completed = [{"code": code, "grade": GRADE[i % 6], "term": TERM[s]} for i, (s, code) in enumerate(core)]
current = CURRENT

evidence = {}
with psycopg.connect(url) as c:
    for done in completed:
        for (skill,) in c.execute("select skill_id from kb.course_skill_mapping where course_code = %s and invalid_at is null order by 1",
                                  (done["code"],)):
            evidence[skill] = {"skill_id": skill, "kind": "GRADE", "score": SCORE[done["grade"]], "reliability": 0.9,
                               "source_ref": "grade:" + done["code"],
                               "observed_at": "2026-05-01" if done["term"].endswith("EVEN") else "2025-12-01"}

# Most of these courses have no skill mapping in the data so without the next lines every
# gap reads zero. Invented evidence, the way the team's own seed students carry it; other goal skills stay open.
grade_of = {d["code"]: d["grade"] for d in completed}
for skill, code in (("sk_eng_math", "MTH113"), ("sk_thermo", "CHE221"), ("sk_heat_transfer", "CHE212"),
                    ("sk_mass_transfer", "CHE213")):
    if code not in grade_of:
        continue
    evidence[skill] = {"skill_id": skill, "kind": "GRADE", "score": SCORE[grade_of[code]], "reliability": 0.9,
                       "source_ref": "grade:" + code, "observed_at": "2026-05-01"}

seed = json.loads((here / "demo_student_shape.json").read_text())  # goals/preferences shape only
seed.update(student_id=SID, persona_tag=f"re-seeded: semester-5 chemical engineering, goal {GOAL_REF} (synthetic)",
            topic_checklist=[], evidence=[{"id": f"E{i}", **e} for i, e in enumerate(evidence.values(), 1)])
seed["profile"] = {"programme_type": "BTECH", "department": "CHE", "programme_id": PID, "year": 3, "cpi": 7.8,
                   "completed": [{"course_code": d["code"], "grade": d["grade"], "term": d["term"]} for d in completed]}
seed["goals"][0]["profile_ref"] = GOAL_REF
seed["goals"][0]["goal_id"] = GOAL_ID
built = build(copy.deepcopy(seed), NOW, {"current_courses": current})
for note in built.get("report", []):
    print("note:", note)
state = _state(built["recommendation"])
done = [state.profile.completed_courses[0].__class__(**d) for d in completed]
slots, notes = remaining_slots(kb, PID, done)
state.profile = Profile.model_validate({**state.profile.model_dump(), "current_term": "2026-ODD", "current_courses": current,
                                        "completed_courses": completed, "remaining_slot_credits": slots})
print("slot notes:", notes, "| evidence rows:", len(evidence))
try:
    print(store.write_student(state, origin="seed").by_table)
finally:
    store.close()

out = RecommendationService().replan(SID, "initial")
rp = out.get("replan", out)
print("plan committed:", out.get("committed"), "| validation ok:", rp.get("validation_ok"),
      "| violations:", [v.get("message", "")[:120] for v in rp.get("validation", [])][:5])
