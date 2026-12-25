"""Goal mapping: PoR / club / interest -> goal, for PoR suggestions (migration 0024, DECISIONS D53)."""
from __future__ import annotations

import json
from pathlib import Path

import psycopg
import pytest

from backend.app.ingest import goal_mapping as G
from backend.app.ingest import xlsx as X
from backend.app.ingest.careers import signal_id

CFG = json.loads(G.CONFIG.read_text(encoding="utf-8"))
WORKBOOK = G.REPO / CFG["file"]
ROLES = G.read_roles(G.REPO / CFG["roles"])
needs_workbook = pytest.mark.skipif(not WORKBOOK.exists(), reason=f"goal mapping workbook not present: {WORKBOOK}")
POR = CFG["sheets"]["PORs-goals"]


def por_rec(row: int, cell: str, l2: str = "Product Management", l3: str = "") -> dict[str, str]:
    return {"_row": str(row), POR["text"]: cell, POR["career"]: "Program coordinator", POR["typical_work"]: "",
            POR["l2"]: l2, POR["l3"]: l3}


def roles(*defs: tuple[str, str, str]) -> list[G.RoleDef]:
    return [G.RoleDef(name=n, kind=k, category=c) for n, k, c in defs]


# ---------------------------------------------------------------- rules
def test_a_por_cell_belongs_to_the_longest_role_it_starts_with():
    b = G.Build(CFG, roles(("Fest head", "por", "fest"), ("Fest head or overall coordinator", "por", "fest")), {})
    b.por("PORs-goals", POR, [por_rec(2, "Fest head or overall coordinator Sets the fest goals"),
                              por_rec(3, "Fest head Chairs the core team")])
    a = b.rows[G.ACTIVITY.table]
    assert [(x.role_id, x.activity) for x in a] == [("por_fest_head_or_overall_coordinator", "Sets the fest goals"),
                                                   ("por_fest_head", "Chairs the core team")]
    # the PoR id is the career map's signal_id for the same cell (joins kb.career_signal)
    assert a[0].activity_id == signal_id("por", "Fest head or overall coordinator Sets the fest goals")


def test_a_cell_matching_no_role_is_rejected_not_guessed():
    b = G.Build(CFG, roles(("Fest head", "por", "fest")), {})
    b.por("PORs-goals", POR, [por_rec(9, "Hall president Runs the hall")])
    assert not b.rows[G.ACTIVITY.table] and b.rejects[0]["row"] == 9 and "no role" in b.rejects[0]["reason"]


def test_an_l3_has_one_parent_and_a_blank_goal_is_skipped_not_rejected():
    b = G.Build(CFG, roles(("Fest head", "por", "fest")), {"product management": "t1:G03"})
    b.por("PORs-goals", POR, [
        por_rec(2, "Fest head A", "Product Management", "Program Manager"),
        por_rec(3, "Fest head B", "Management Consulting & Strategy", "Program Manager"),   # second parent
        por_rec(4, "Fest head C", "", "")])                                                # source gap
    b.finish()
    assert [x["row"] for x in b.rejects] == [3] and "exactly one parent" in b.rejects[0]["reason"]
    assert any("no goal (L2)" in w["reason"] for w in b.warnings)
    l2 = {g.l2_id: g for g in b.rows[G.L2.table]}
    assert l2["l2_product_management"].workbook_goal_id == "t1:G03"
    assert b.rows[G.L3.table][0].l2_id == "l2_product_management"


# ---------------------------------------------------------------- the real workbook
@pytest.fixture(scope="module")
def built():
    return G.build(CFG, WORKBOOK, ROLES, {})


@needs_workbook
def test_build_counts(built):
    n = {t.split(".")[1]: len(r) for t, r in built.rows.items()}
    assert n == {"goal_l2": 33, "goal_l3": 106, "campus_role": 121, "campus_role_activity": 249,
                 "interest_goal": 339}
    assert built.rows_read == 589 and not built.rejects
    acts = built.rows[G.ACTIVITY.table]
    assert sum(a.kind == "por" for a in acts) == 175 and sum(a.kind == "club" for a in acts) == 74
    assert sum(a.l3_id is None for a in acts) == 37                     # PoR rows that name no role
    assert sum(i.kind == "ambition" for i in built.rows[G.INTEREST.table]) == 94
    skipped = [w for w in built.warnings if w["reason"].startswith("skipped")]
    assert [w["key"] for w in skipped] == ["PORs-goals row 156"]


@needs_workbook
def test_every_activity_is_the_rest_of_its_cell(built):
    roles_by_id = {G.role_id(r): r for r in ROLES}
    for a in built.rows[G.ACTIVITY.table]:
        if a.kind == "por":
            assert a.source_text == f"{roles_by_id[a.role_id].name} {a.activity}"
            assert a.activity[0].isupper(), a.source_text          # the behaviour starts the sentence


# ---------------------------------------------------------------- loader (Postgres)
def _q(url: str, sql: str, args: tuple = ()) -> list[tuple]:
    with psycopg.connect(url) as c:
        return c.execute(sql, args).fetchall()


def _workbook_goal(url: str, gid: str, name: str) -> None:
    with psycopg.connect(url) as c:
        c.execute("INSERT INTO kb.workbook_goal (id, source_key, code, name) VALUES (%s, 't1', %s, %s)",
                  (gid, gid.split(":")[1], name))


@needs_workbook
def test_load_is_idempotent_links_goals_and_serves_suggestions(pg, db_url):
    _workbook_goal(db_url, "t1:G03", "Product Management")
    r1 = G.load(pg)["run"]
    assert r1["status"] == "done_with_issues" and r1["inserted"] == 33 + 106 + 121 + 249 + 339
    assert not [x for x in r1["rejects"] if x["row"] is not None]
    assert sum(x["reason"].startswith("pending_reference") for x in r1["rejects"]) == 32   # only one goal seeded
    r2 = G.load(pg)
    assert r2["run"]["unchanged"] == r1["inserted"] and r2["run"]["inserted"] == r2["run"]["updated"] == 0
    assert r2["kb_rebuilt"] is None
    assert _q(db_url, "SELECT workbook_goal_id FROM kb.goal_l2 WHERE l2_id = 'l2_product_management'") == \
        [("t1:G03",)]
    # the suggestion read: PoRs for a goal, most activities first, with the reasons
    top = _q(db_url, "SELECT role_name, activities FROM kb.v_campus_role_goal WHERE l2_id = 'l2_product_management' "
                     "AND kind = 'por' ORDER BY activities DESC, role_name LIMIT 3")
    assert top and top[0][1] >= top[-1][1] >= 1
    why = _q(db_url, "SELECT a.activity FROM kb.v_campus_role_goal v, jsonb_array_elements_text(v.activity_ids) i, "
                     "kb.campus_role_activity a WHERE a.activity_id = i AND v.role_id = "
                     "'por_fest_head_or_overall_coordinator' AND v.l2_id = 'l2_product_management'")
    assert ("Sets the fest goals, agrees budgets and owns deadlines across verticals",) in why


@needs_workbook
def test_a_changed_row_retires_the_old_version(pg, db_url, monkeypatch):
    G.load(pg)
    real = X.read_workbook

    def edited(path, only=None):
        wb = real(path, only)
        wb["PORs-goals"].rows[2]["A"] = "Fest head or overall coordinator Writes the fest charter"
        return wb

    monkeypatch.setattr(G, "read_workbook", edited)
    r = G.load(pg)["run"]
    assert r["inserted"] == 1 and r["invalidated"] == 1
    old = signal_id("por", "Fest head or overall coordinator Sets the fest goals, agrees budgets and owns deadlines "
                           "across verticals")
    assert _q(db_url, "SELECT invalid_at IS NOT NULL FROM kb.campus_role_activity WHERE activity_id = %s",
              (old,)) == [(True,)]


@needs_workbook
def test_rejected_rows_turn_invalidation_off(pg, db_url, tmp_path):
    G.load(pg)
    cfg = dict(CFG)
    roles = json.loads((G.REPO / CFG["roles"]).read_text(encoding="utf-8"))
    roles["roles"] = [r for r in roles["roles"] if r["name"] != "Fest head or overall coordinator"]
    (tmp_path / "roles.json").write_text(json.dumps(roles), encoding="utf-8")
    cfg["roles"] = str(tmp_path / "roles.json")
    (tmp_path / "sources.json").write_text(json.dumps(cfg), encoding="utf-8")
    out = G.load(pg, config=tmp_path / "sources.json")
    assert out["summary"]["invalidation"].startswith("off")
    assert sum(x["row"] is not None for x in out["run"]["rejects"]) == 3   # the fest head's three rows
    assert out["run"]["invalidated"] == 0                                   # nothing retired
    assert _q(db_url, "SELECT count(*) FROM kb.campus_role_activity WHERE invalid_at IS NULL") == [(249,)]


@needs_workbook
def test_dry_run_writes_nothing(pg, db_url):
    assert G.load(pg, dry_run=True)["run"]["inserted"] > 0
    assert _q(db_url, "SELECT count(*) FROM kb.campus_role") == [(0,)]


@needs_workbook
def test_chat_reader_can_read_the_suggestion_view(pg, db_url):
    G.load(pg)
    with psycopg.connect(db_url) as c:
        c.execute("SET ROLE kb_reader")
        assert c.execute("SELECT count(*) FROM kb.v_campus_role_goal").fetchone()[0] > 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE kb.campus_role SET name = 'x'")


def test_a_bad_category_in_the_role_list_is_refused():
    with pytest.raises(ValueError):
        G.RoleDef(name="Chess club", kind="club", category="board_games")
