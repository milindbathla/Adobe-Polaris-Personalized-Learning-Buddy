"""CLI: python -m assessment_agent --students S1024,S2001 --out out/assess

Generates questions.csv + rubrics.csv for reviewing generated-item quality, for students of the shared student
record (Postgres, DATABASE_URL). Skills, goals and priors come from there (decision D33).
--dry-run prints the blueprint and priors without calling the LLM.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

from .blueprint import build_blueprint
from .taxonomy import ASSESSMENT_TYPES


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="assessment_agent", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--students", default="", help="comma list of student ids (default: every student)")
    ap.add_argument("--types", default="warmup,practice,goal_mastery",
                    help=f"comma list of assessment types: {','.join(ASSESSMENT_TYPES)}")
    ap.add_argument("--skills", default="", help="restrict to these catalogue skill ids (sk_* / nc_* / cs_*)")
    ap.add_argument("--n-items", type=int, default=None, help="override items per skill / per assessment")
    ap.add_argument("--max-students", type=int, default=None)
    ap.add_argument("--out", default="out/assessment")
    ap.add_argument("--dry-run", action="store_true", help="blueprint + priors only, no LLM calls")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    types = [t.strip() for t in args.types.split(",") if t.strip()]
    bad = [t for t in types if t not in ASSESSMENT_TYPES]
    if bad:
        ap.error(f"unknown assessment types: {bad}")

    from .service import AssessmentService

    svc = AssessmentService()
    skills = [s.strip() for s in args.skills.split(",") if s.strip()] or None
    if skills and any(not svc.catalog.has(s) for s in skills):
        ap.error(f"unknown skills in {skills}")
    ids = [s.strip() for s in args.students.split(",") if s.strip()] or svc.rec_store().list_students()
    profiles = [svc._profile(sid) for sid in ids][: args.max_students]

    if args.dry_run:
        for p in profiles:
            print(json.dumps(p.summary()))
            for s, pr in p.priors.items():
                print(f"  prior {s:28s} P(L0)={pr.p_l0:.3f} n0={pr.n0:.1f} "
                      + " ".join(f"{x['layer']}={x['x']:.2f}x{x['n']:.1f}" for x in pr.sources))
            for t in types:
                for c in build_blueprint(p, t, skills=skills, n_items=args.n_items):
                    print(f"  [{t}] {c.skill} bloom={c.bloom_level} {c.difficulty_band} {c.format} x{c.count}")
        return 0

    summary = run(svc, profiles, types, args.out, n_items=args.n_items, skills=skills)
    print(json.dumps({k: v for k, v in summary.items() if k != "generation_failure_samples"}, indent=2))
    return 0


def predict_for_student(item, profile) -> float:
    """p_hat before the first attempt: blended IRT/BKT, or noisy-AND when layers span several skills."""
    from .signals import p_hat_noisy_and, p_hat_single, slip_for

    pri = profile.priors
    layer_skills = [ly.skill_id for ly in item.layers]
    slip = slip_for(item.skill_primary)
    if len(set(layer_skills)) > 1:
        return p_hat_noisy_and([pri[s].p_l0 for s in layer_skills], slip, item.guess_c)
    p = pri[item.skill_primary]
    return p_hat_single(p.theta0, item.difficulty_b, item.guess_c, p.p_l0, slip)


def run(svc, profiles, types, out_dir, n_items=None, skills=None, poll_s: float = 3.0) -> dict:
    """Curation run through the service (so through writer.py): blueprint -> generate_items job ->
    questions.csv + rubrics.csv. The removed pipeline.py ran its own legacy generate/validate loop."""
    import time

    from .blueprint import Cell

    cells, failures, items = [], [], []
    for p in profiles:
        for t in types:
            slots = svc.build_blueprint(p.respondent_id, t, skills=skills, n_items=n_items)["slots"]
            if not slots:
                continue
            cells += [Cell(**{k: v for k, v in s.items() if k in Cell.__dataclass_fields__}) for s in slots]
            job = svc.generate_items(p.respondent_id, slots)
            while (j := svc.get_job(job["job_id"]))["status"] not in ("done", "failed"):
                time.sleep(poll_s)
            items += [svc.store.load_item(i) for i in j.get("validated_item_ids", [])]
            failures += [{"student_id": p.respondent_id, "assessment_type": t, "cell_id": c,
                          "errors": (j.get("reject_reasons") or {}).get(str(c), [])} for c in j.get("failed_slots", [])]
            if j["status"] == "failed":
                failures.append({"student_id": p.respondent_id, "assessment_type": t, "errors": [j.get("error")]})
    from .export import write_outputs

    by_id = {p.respondent_id: p for p in profiles}
    p_hats = {it.item_id: predict_for_student(it, by_id[it.cell["student_id"]]) for it in items}
    usage = svc._llm.usage.as_dict() if svc._llm else {}
    summary = write_outputs(out_dir, items, p_hats, cells, failures, usage)
    summary["out_dir"] = str(out_dir)
    return summary


if __name__ == "__main__":
    sys.exit(main())
