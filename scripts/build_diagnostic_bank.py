"""Fill the shared question bank that onboarding's diagnostic reads (onboarding/questions.py `diag_plan`).

The diagnostic serves only validated, shared items: ``assessment.item`` rows with ``status = 'validated'``,
``student_id IS NULL`` and an mcq / numeric format. This script asks the assessment engine to generate and validate
mcq_4 items per skill (writer.py: variants of kb.source_question questions) in shared mode, so they land there.

    python scripts/build_diagnostic_bank.py --goals g_software_sde          # the skills that goal's check picks
    python scripts/build_diagnostic_bank.py --skills sk_dsa sk_probability  # named skills
    python scripts/build_diagnostic_bank.py --all-goals --dry-run           # what a full run would generate

Each skill gets one item per Bloom level in --levels (easy to hard), so the diagnostic can step up or down. Skills
that already have that many shared validated items are skipped, so a rerun only fills gaps. The LLM is called
through the engine's configured client (LiteLLM); nothing else leaves the machine.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import envfile  # noqa: E402

envfile.load()

# Bloom level -> difficulty band: the diagnostic starts near level 3 and moves after each answer (flow.next_diag_item)
BAND = {1: "easy", 2: "easy", 3: "medium", 4: "hard", 5: "hard", 6: "hard"}


def diagnostic_skills(goal_ids: list[str] | None) -> list[str]:
    """The skills onboarding's check picks for each goal when the student has no evidence yet."""
    from backend.app.db.database import database_url
    from onboarding import assess as A, config as C
    from onboarding.service import OnboardingService

    svc = OnboardingService(database_url())
    kb, cfg = svc.rec.load_kb(), C.thresholds()
    if not goal_ids:
        goal_ids = [r["engine_id"] for r in svc.store.conn().execute(
            "SELECT engine_id FROM kb.concept WHERE (detail ->> 'engine_goal')::boolean IS TRUE ORDER BY engine_id")]
    out: list[str] = []
    for gid in goal_ids:
        sel = A.select_diagnostic(A.assess_outcomes(A.requirement_model(kb, gid, cfg), []), cfg)
        if not sel["selected_skill_ids"]:
            print(f"  {gid}: no diagnostic skills (unknown goal?)")
        out += [s for s in sel["selected_skill_ids"] if s not in out]
    return out


def shared_levels(store, skills: list[str]) -> dict[str, set[int]]:
    """Bloom levels each skill already has a shared validated item at."""
    rows = store.conn().execute(
        "SELECT DISTINCT skill_primary, bloom_level FROM assessment.item WHERE status = 'validated' "
        "AND invalid_at IS NULL AND student_id IS NULL AND skill_primary = ANY(%s)", (skills,)).fetchall()
    out: dict[str, set[int]] = {}
    for r in rows:
        out.setdefault(r["skill_primary"], set()).add(r["bloom_level"])
    return out


def course_for(svc, skill: str) -> str:
    """A course whose syllabus teaches the skill. Without one the item is not tied to a syllabus topic and the
    validator's topic_in_syllabus check rejects it (the first pilot lost every DSA and programming slot that way)."""
    for ch in svc.kb.retrieve(skill, k=4):
        if getattr(ch, "course_code", "") and svc.kb.by_course(ch.course_code) is not None:
            return ch.course_code
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    pick = ap.add_mutually_exclusive_group(required=True)
    pick.add_argument("--goals", nargs="+", help="engine goal ids (g_software_sde ...)")
    pick.add_argument("--all-goals", action="store_true", help="every engine goal")
    pick.add_argument("--skills", nargs="+", help="skill ids (sk_* / nc_* / cs_*)")
    ap.add_argument("--levels", nargs="+", type=int, default=[2, 3, 4], help="Bloom levels, one item each")
    ap.add_argument("--host", default="S1024", help="a synthetic student that hosts the jobs (its profile is not used)")
    ap.add_argument("--sk-only", action="store_true", help="keep only sk_* skills (leave out nc_* practice skills)")
    ap.add_argument("--course", nargs="+", default=[], metavar="SKILL=COURSE",
                    help="ground a skill in this course (the catalogue's course map is wrong for some skills, e.g. "
                         "sk_dsa=ESO207)")
    ap.add_argument("--dry-run", action="store_true", help="print what would be generated, call no model")
    a = ap.parse_args()

    from assessment_agent.service import AssessmentService

    skills = a.skills or diagnostic_skills(None if a.all_goals else a.goals)
    if a.sk_only:
        skills = [s for s in skills if s.startswith("sk_")]
    svc = AssessmentService()
    unknown = [s for s in skills if not svc.catalog.has(s)]
    skills = [s for s in skills if svc.catalog.has(s)]
    if unknown:
        print(f"not in the skill catalogue, left out: {unknown}")
    have = shared_levels(svc.store, skills)
    todo = [(s, b) for s in skills for b in a.levels if b not in have.get(s, set())]
    print(f"{len(skills)} skills; {len(todo)} slots to fill (one per missing Bloom level)")
    if a.dry_run or not todo:
        for s, b in todo:
            print(f"  {s} bloom {b} (course {course_for(svc, s) or 'none'})")
        return 0

    t0 = time.time()
    forced = dict(x.split("=", 1) for x in a.course)
    courses = {s: forced.get(s) or course_for(svc, s) for s in dict.fromkeys(s for s, _ in todo)}
    cells = [{"skill": s, "bloom_level": b, "format": "mcq_4", "difficulty_band": BAND[b], "course_code": courses[s],
              "reason": "shared bank for the onboarding diagnostic"} for s, b in todo]
    bp = svc.build_blueprint(a.host, "check_level", cells=cells)
    job_id = svc.generate_items(a.host, bp["slots"], shared=True)["job_id"]
    print(f"job {job_id}: {len(bp['slots'])} slots")
    svc._jobs.shutdown(wait=True)
    job = svc.get_job(job_id)
    after = shared_levels(svc.store, skills)
    print(f"status {job['status']} in {time.time() - t0:.0f}s: {len(job['validated_item_ids'])} validated, "
          f"{len(job['failed_slots'])} slots unfilled, raw LLM calls {job.get('raw_calls')}")
    if job.get("error"):
        print("error:", job["error"])
    for s in skills:
        print(f"  {s}: levels {sorted(have.get(s, set()))} -> {sorted(after.get(s, set()))}")
    return 0 if job["status"] == "done" else 1


if __name__ == "__main__":
    raise SystemExit(main())
