"""Restore seed state (CLAUDE.md 9.2): drop every schema we own, re-run the migrations, reload the seeds.
Admin edits, Adminer edits and later ingests are discarded. The admin UI's reset calls ``reset()``.

    python -m backend.app.db.reset --yes
"""
from __future__ import annotations

import argparse
from typing import Any

import psycopg

OWNED_SCHEMAS = ("admin", "ingest", "kb", "student", "assessment", "orchestrator", "onboarding", "teachback", "chat")


def reset(conninfo: str) -> dict[str, Any]:
    from backend.app.ingest import careers as CE
    from backend.app.ingest import goal_mapping as GM
    from backend.app.ingest import nptel as NP
    from backend.app.ingest import nptel_approved as NA
    from backend.app.ingest import research_map as RM
    from backend.app.ingest import search_index as SI
    from backend.app.ingest import concept_links as CL
    from backend.app.ingest import courses as C
    from backend.app.ingest import load as W
    from backend.app.ingest import placement as P
    from backend.app.ingest import reference as RF
    from backend.app.ingest import skill_rubric as SR
    from backend.app.ingest import source_questions as SQ
    from backend.app.ingest import minors as MN
    from backend.app.seed import recommender as L
    from recommendation_system.src.pg_store import PgStore

    from .migrate import migrate

    with psycopg.connect(conninfo, autocommit=True) as c:
        with c.transaction():
            for s in OWNED_SCHEMAS:
                c.execute(f"DROP SCHEMA IF EXISTS {s} CASCADE")
            c.execute("DROP TABLE IF EXISTS public.schema_migrations")
    applied = migrate(conninfo)
    store = PgStore(conninfo)
    try:
        out = {"migrations": applied, "kb": L.load_kb(store), "students": L.load_students(store)}
        out["reference"] = RF.load_all(store)        # rulebook, offerings, academic calendar, exams (D35)
        out["goal_workbooks"] = W.load_all(store)  # after the KB: course links are checked against kb.skill
        out["placement_insights"] = P.load(store)  # after the KB: skill / goal references are checked
        out["courses"] = C.load_all(store)          # catalogue + central course -> skill map
        out["skill_rubric"] = SR.load_all(store)    # course -> skill rubric map (no weights, D23)
        out["careers"] = CE.load(store)             # career exploration map; embeddings are a separate pass (D24)
        out["goal_mapping"] = GM.load(store)        # PoR / club / interest -> goal (D53); after workbooks, careers
        out["research_map"] = RM.load(store)        # faculty research interests; embeddings separate (D26)
        out["nptel"] = NP.load(store)               # NPTEL courses and lectures; embeddings separate (D29)
        out["nptel_approved"] = NA.load(store)      # pre-approved MOOC / NPTEL list (OE credit transfer, D32)
        out["question_bank"] = SQ.load(store)       # department question sheets (D34); after the catalogue
        out["minors"] = MN.load(store)              # active Minors and their courses (D42); after the catalogue
        out["search_index"] = SI.build(conninfo)    # chat entity index, last: it reads every partition
        out["concept_links"] = CL.build(conninfo)   # crosswalk over the index (D92); vectors only if stored
        return out
    finally:
        store.close()


def main(argv: list[str] | None = None) -> int:
    from .database import database_url

    ap = argparse.ArgumentParser(prog="backend.app.db.reset")
    ap.add_argument("--yes", action="store_true", help="confirm: discards every admin edit and ingest")
    a = ap.parse_args(argv)
    if not a.yes:
        print("refusing to reset without --yes (this discards all admin edits and ingests)")
        return 2
    out = reset(database_url())
    for k in ("kb", "students"):
        r = out[k]
        print(f"{k}: +{r['inserted']} rejected {r['rejected']} ({r['status']})")
    for k, r in out["reference"].items():
        print(f"{k}: +{r['inserted']} rejected {r['rejected']} ({r['status']})")
    gw = out["goal_workbooks"]
    for k, r in [*gw["workbooks"].items(), ("noncourse_skill", gw["noncourse_skill"])]:
        print(f"goal workbook {k}: +{r['inserted']} warnings {r['rejected']} ({r['status']})")
    for p in gw["missing"]:
        print(f"goal workbook missing (skipped): {p}")
    pi = out["placement_insights"]
    print(f"placement insights: +{pi['inserted']} issues {pi['rejected']} ({pi['status']})")
    co = out["courses"]
    for k in ("catalogue", "course_workbooks"):
        print(f"{k}: +{co[k]['inserted']} warnings {co[k]['rejected']} ({co[k]['status']})")
    for p in co["missing"]:
        print(f"course source missing (skipped): {p}")
    sr = out["skill_rubric"]
    if sr["rubric"]:
        print(f"skill rubric: +{sr['rubric']['inserted']} warnings {sr['rubric']['rejected']} ({sr['rubric']['status']})")
    for p in sr["missing"]:
        print(f"skill rubric source missing (skipped): {p}")
    ce = out["careers"]
    if ce["run"]:
        print(f"career exploration: +{ce['run']['inserted']} rejected {ce['run']['rejected']} ({ce['run']['status']})"
              " - run `make careers-embed` for similarity search")
    for p in ce["missing"]:
        print(f"career exploration source missing (skipped): {p}")
    gm = out["goal_mapping"]
    if gm["run"]:
        print(f"goal mapping: +{gm['run']['inserted']} issues {gm['run']['rejected']} ({gm['run']['status']})")
    for p in gm["missing"]:
        print(f"goal mapping source missing (skipped): {p}")
    rm = out["research_map"]
    if rm["run"]:
        print(f"research map: +{rm['run']['inserted']} rejected {rm['run']['rejected']} ({rm['run']['status']})"
              " - run `make research-embed` for similarity search")
    for p in rm["missing"]:
        print(f"research map source missing (skipped): {p}")
    np_ = out["nptel"]
    if np_["run"]:
        print(f"nptel: +{np_['run']['inserted']} rejected {np_['run']['rejected']} ({np_['run']['status']})"
              " - run `make nptel-embed` for similarity search")
    for p in np_["missing"]:
        print(f"nptel source missing (skipped): {p}")
    qb = out["question_bank"]
    for k, r in qb["runs"].items():
        print(f"question bank {k}: +{r['inserted']} issues {r['rejected']} ({r['status']})")
    for p in qb["missing"]:
        print(f"question bank source missing (skipped): {p}")
    mn = out["minors"]
    if mn["run"]:
        print(f"minors: +{mn['run']['inserted']} rejected {mn['run']['rejected']} skipped {len(mn['skipped'])} "
              f"({mn['run']['status']})")
    for p in mn["missing"]:
        print(f"minors source missing (skipped): {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
