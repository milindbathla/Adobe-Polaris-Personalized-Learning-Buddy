"""Goal mapping: campus roles, clubs and interests -> the goal they build toward (migration 0024, DECISIONS D53).

    python -m backend.app.ingest.goal_mapping load             # xls/goal mapping/Goal Mapping.xlsx -> Postgres
    python -m backend.app.ingest.goal_mapping load --dry-run

Used to suggest which PoR or club a student should take for their goal: ``kb.v_campus_role_goal`` lists, per role and
goal, the activities that point there; code ranks them. One ``ingest.ingest_run`` (entity ``goal_mapping``) covers the
whole workbook. Upserts are by natural key, so loading the same file twice changes nothing; a row missing from a new
version of the file gets ``invalid_at``.

* The PoR sheet's first cell fuses the role and what the student did in it, with no separator. The role is the
  longest name in ``data/seed/goal_mapping/campus_roles.json`` (reviewed) that the cell starts with; the rest is the
  activity. A row that matches no role is rejected, never guessed.
* PoR and interest rows are keyed by the career map's ``signal_id`` (careers.py, D24) for the same text, so they join
  ``kb.career_signal``. Club rows use ``signal_id('club', group | activity)``.
* An L2 goal is linked to the ``kb.workbook_goal`` of the same name; one with none is stored and reported as a
  ``pending_reference``. Every L3 must have exactly one parent L2: a second parent rejects the row.
* Any rejected row turns off invalidation for that run (as in D23), so a damaged file cannot retire loaded rows. A row
  the source maps to no goal is skipped with a warning instead: it is a gap in the source, not damage.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, ValidationError

from backend.app.seed.recommender import Run, file_hash
from recommendation_system.src.pg_store import Entity, PgStore, WriteCounts

from .careers import clean, key_text, kind_of, signal_id, slug
from .xlsx import read_workbook

REPO = Path(__file__).resolve().parents[3]
CONFIG = REPO / "data" / "seed" / "goal_mapping" / "sources.json"
PARTITION = "goal_mapping"
SOURCE_TYPE = "open_resource"
Category = Literal["fest", "student_body", "hall", "cell", "club", "sports", "community", "competition"]


# ====================================================================== contracts
class _M(BaseModel):
    model_config = {"extra": "forbid"}


class RoleDef(_M):                       # one entry of campus_roles.json
    name: str = Field(min_length=1)
    kind: Literal["por", "club"]
    category: Category


class GoalL2(_M):
    l2_id: str = Field(pattern=r"^l2_[a-z0-9_]+$")
    name: str = Field(min_length=1)
    workbook_goal_id: Optional[str] = None


class GoalL3(_M):
    l3_id: str = Field(pattern=r"^l3_[a-z0-9_]+$")
    name: str = Field(min_length=1)
    l2_id: str


class CampusRole(_M):
    role_id: str = Field(pattern=r"^(por|club)_[a-z0-9_]+$")
    name: str = Field(min_length=1)
    kind: Literal["por", "club"]
    category: Category


class RoleActivity(_M):
    activity_id: str = Field(pattern=r"^sig_[0-9a-f]{12}$")
    role_id: str
    kind: Literal["por", "club"]
    activity: str = Field(min_length=1)
    source_text: str = ""
    skill_practised: str = ""
    career_to_explore: str = ""
    typical_work: str = ""
    l2_id: str
    l3_id: Optional[str] = None
    source_sheet: str
    source_row: int


class InterestGoal(_M):
    signal_id: str = Field(pattern=r"^sig_[0-9a-f]{12}$")
    kind: Literal["interest", "ambition"]
    text: str = Field(min_length=1)
    l2_id: str
    l3_id: Optional[str] = None
    source_sheet: str
    source_row: int


S, J = "scalar", "jsonb"


def _ent(table: str, key: str, **cols: str) -> Entity:
    return Entity(table, BaseModel, key, dict(cols))


L2 = _ent("kb.goal_l2", "l2_id", name=S, workbook_goal_id=S)
L3 = _ent("kb.goal_l3", "l3_id", name=S, l2_id=S)
ROLE = _ent("kb.campus_role", "role_id", name=S, kind=S, category=S)
ACTIVITY = _ent("kb.campus_role_activity", "activity_id", role_id=S, kind=S, activity=S, source_text=S,
                skill_practised=S, career_to_explore=S, typical_work=S, l2_id=S, l3_id=S, source_sheet=S,
                source_row=S)
INTEREST = _ent("kb.interest_goal", "signal_id", kind=S, text=S, l2_id=S, l3_id=S, source_sheet=S, source_row=S)
TABLES = (L2, L3, ROLE, ACTIVITY, INTEREST)


def role_id(r: RoleDef) -> str:
    return f"{r.kind}_{slug(r.name)}"


def l2_id(name: str) -> str:
    return "l2_" + slug(name)


def l3_id(name: str) -> str:
    return "l3_" + slug(name)


# ====================================================================== build rows from the workbook
class Build:
    """Every row of the workbook, checked. ``rejects`` are rows not loaded; ``warnings`` are loaded rows to look at."""

    def __init__(self, cfg: dict[str, Any], roles: list[RoleDef], workbook_goals: dict[str, str]):
        self.cfg, self.workbook_goals = cfg, workbook_goals
        self.rows: dict[str, list[BaseModel]] = {e.table: [] for e in TABLES}
        self.rejects: list[dict[str, Any]] = []
        self.warnings: list[dict[str, Any]] = []
        self.rows_read = 0
        self._l2: dict[str, GoalL2] = {}
        self._l3: dict[str, GoalL3] = {}
        self._roles = {role_id(r): r for r in roles}
        self._por_names = sorted((r for r in roles if r.kind == "por"), key=lambda r: -len(r.name))
        self._club_names = {key_text(r.name): r for r in roles if r.kind == "club"}
        self._seen: set[str] = set()

    # -------------------------------------------------------------- shared pieces
    def reject(self, sheet: str, row: int, why: str) -> None:
        self.rejects.append({"row": row, "key": sheet, "reason": why})

    def warn(self, key: str, why: str) -> None:
        self.warnings.append({"row": None, "key": key, "reason": why})

    def goal(self, sheet: str, row: int, l2_name: str, l3_name: str) -> Optional[tuple[str, Optional[str]]]:
        l2_name, l3_name = clean(l2_name), clean(l3_name)
        if not l2_name:
            # the source maps this row to no goal: nothing to point at, so it is skipped, not a damaged row (a
            # reject would turn invalidation off for every later load of this file)
            self.warn(f"{sheet} row {row}", "skipped: the source gives no goal (L2) for this row")
            return None
        gid = l2_id(l2_name)
        if gid in self._l2 and self._l2[gid].name != l2_name:
            self.reject(sheet, row, f"goal {l2_name!r} collides with {self._l2[gid].name!r} on id {gid}")
            return None
        if not l3_name:
            self._add_l2(gid, l2_name)
            return gid, None
        rid = l3_id(l3_name)
        if rid in self._l3 and (self._l3[rid].l2_id != gid or self._l3[rid].name != l3_name):
            self.reject(sheet, row, f"role {l3_name!r} is already under goal {self._l3[rid].l2_id}; "
                                    "an L3 has exactly one parent goal")
            return None
        self._add_l2(gid, l2_name)
        if rid not in self._l3:
            self._l3[rid] = GoalL3(l3_id=rid, name=l3_name, l2_id=gid)
        return gid, rid

    def _add_l2(self, gid: str, name: str) -> None:
        if gid not in self._l2:
            self._l2[gid] = GoalL2(l2_id=gid, name=name, workbook_goal_id=self.workbook_goals.get(key_text(name)))

    def _unique(self, sheet: str, row: int, sid: str) -> bool:
        if sid in self._seen:
            self.reject(sheet, row, f"duplicate of an earlier row (same text, id {sid})")
            return False
        self._seen.add(sid)
        return True

    def _add(self, sheet: str, row: int, model: type[BaseModel], **data: Any) -> None:
        try:
            self.rows[{RoleActivity: ACTIVITY.table, InterestGoal: INTEREST.table}[model]].append(
                model.model_validate(data))
        except ValidationError as e:
            self.reject(sheet, row, "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()))

    # -------------------------------------------------------------- sheets
    def por(self, sheet: str, spec: dict[str, str], recs: list[dict[str, str]]) -> None:
        for r in recs:
            self.rows_read += 1
            row, cell = int(r["_row"]), clean(r.get(spec["text"], ""))
            role = next((x for x in self._por_names if cell.startswith(x.name + " ")), None)
            if role is None:
                self.reject(sheet, row, f"no role in campus_roles.json starts this cell: {cell[:70]!r}")
                continue
            g = self.goal(sheet, row, r.get(spec["l2"], ""), r.get(spec["l3"], ""))
            sid = signal_id("por", cell)       # the career map's id for this PoR text (joins kb.career_signal)
            if g is None or not self._unique(sheet, row, sid):
                continue
            self._add(sheet, row, RoleActivity, activity_id=sid, role_id=role_id(role), kind="por",
                      activity=cell[len(role.name):].strip(), source_text=cell,
                      career_to_explore=clean(r.get(spec["career"], "")),
                      typical_work=clean(r.get(spec["typical_work"], "")), l2_id=g[0], l3_id=g[1],
                      source_sheet=spec["label"], source_row=row)

    def club(self, sheet: str, spec: dict[str, str], recs: list[dict[str, str]]) -> None:
        for r in recs:
            self.rows_read += 1
            row, group, act = int(r["_row"]), clean(r.get(spec["group"], "")), clean(r.get(spec["activity"], ""))
            role = self._club_names.get(key_text(group))
            if role is None:
                self.reject(sheet, row, f"club group {group!r} is not in campus_roles.json")
                continue
            if not act:
                self.reject(sheet, row, "no activity")
                continue
            g = self.goal(sheet, row, r.get(spec["l2"], ""), r.get(spec["l3"], ""))
            sid = signal_id("club", f"{group} | {act}")
            if g is None or not self._unique(sheet, row, sid):
                continue
            self._add(sheet, row, RoleActivity, activity_id=sid, role_id=role_id(role), kind="club", activity=act,
                      source_text=f"{group} | {act}", skill_practised=clean(r.get(spec["skill"], "")),
                      l2_id=g[0], l3_id=g[1], source_sheet=spec["label"], source_row=row)

    def interest(self, sheet: str, spec: dict[str, str], recs: list[dict[str, str]]) -> None:
        for r in recs:
            self.rows_read += 1
            row, raw = int(r["_row"]), r.get(spec["text"], "")
            text = clean(raw)
            if not text:
                self.reject(sheet, row, "empty interest cell")
                continue
            # same kind rule as the career map's Career lookup sheet, so the id equals its signal_id
            kind = kind_of({"sheet": "career_lookup", "raw_cue": raw, "cue": text})
            g = self.goal(sheet, row, r.get(spec["l2"], ""), r.get(spec["l3"], ""))
            sid = signal_id(kind, text)
            if g is None or not self._unique(sheet, row, sid):
                continue
            self._add(sheet, row, InterestGoal, signal_id=sid, kind=kind, text=text, l2_id=g[0], l3_id=g[1],
                      source_sheet=spec["label"], source_row=row)

    def finish(self) -> None:
        self.rows[L2.table] = list(self._l2.values())
        self.rows[L3.table] = list(self._l3.values())
        self.rows[ROLE.table] = [CampusRole(role_id=rid, name=r.name, kind=r.kind, category=r.category)
                                 for rid, r in self._roles.items()]
        used = {a.role_id for a in self.rows[ACTIVITY.table]}
        for rid in self._roles:
            if rid not in used:
                self.warn(rid, "role has no activity in this workbook (loaded, never suggested)")
        for g in self._l2.values():
            if g.workbook_goal_id is None:
                self.warn(g.l2_id, f"pending_reference: no kb.workbook_goal named {g.name!r}")


def read_roles(path: Path) -> list[RoleDef]:
    roles = [RoleDef.model_validate(r) for r in json.loads(path.read_text(encoding="utf-8"))["roles"]]
    ids = [role_id(r) for r in roles]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        raise ValueError(f"campus_roles.json: names that give the same id: {dup}")
    return roles


def build(cfg: dict[str, Any], workbook: Path, roles: list[RoleDef], workbook_goals: dict[str, str]) -> Build:
    sheets = cfg["sheets"]
    wb = read_workbook(workbook, only=lambda n: n in sheets)
    b = Build(cfg, roles, workbook_goals)
    for name, spec in sheets.items():
        if name not in wb:
            raise ValueError(f"sheet {name!r} is missing")
        first = spec.get("text") or spec["group"]
        recs = wb[name].table(first)
        if not recs:
            raise ValueError(f"sheet {name!r}: no table under a header starting {first!r}")
        getattr(b, spec["kind"])(name, spec, recs)
    b.finish()
    return b


# ====================================================================== load
def _ords(table: str, rows: list[BaseModel]) -> list[int]:
    """Display order local to the parent, so one added row does not re-version rows under other parents."""
    parent = {L3.table: "l2_id", ACTIVITY.table: "role_id"}.get(table)
    if parent is None:
        return [0] * len(rows) if table == INTEREST.table else list(range(len(rows)))   # interests: by source_row
    seen: dict[str, int] = defaultdict(int)
    out = []
    for r in rows:
        k = getattr(r, parent)
        out.append(seen[k])
        seen[k] += 1
    return out


def _db_rows(ent: Entity, rows: list[BaseModel]) -> list[dict[str, Any]]:
    out = []
    for r, o in zip(rows, _ords(ent.table, rows)):
        d = r.model_dump()
        out.append({ent.key: d[ent.key], **{c: d[c] for c in ent.columns}, "extra": {}, "ord": o})
    return out


def load(store: PgStore, *, config: Path = CONFIG, dry_run: bool = False) -> dict[str, Any]:
    cfg = json.loads(config.read_text(encoding="utf-8"))
    workbook, roles_path = REPO / cfg["file"], REPO / cfg["roles"]
    out: dict[str, Any] = {"missing": [], "run": None, "summary": {}, "kb_rebuilt": None}
    if not workbook.exists():
        out["missing"].append(_rel(workbook))
        return out
    run = Run(store, PARTITION, _rel(workbook), file_hash([workbook, roles_path, config]), dry_run, origin="ingest")
    c = store.conn()
    wgoals = {key_text(r["name"]): r["id"] for r in
              c.execute("SELECT id, name FROM kb.workbook_goal WHERE invalid_at IS NULL ORDER BY id")}
    try:
        b = build(cfg, workbook, read_roles(roles_path), wgoals)
    except Exception as e:  # noqa: BLE001  a bad file fails its run, recorded, not a crash
        run.rejects.append({"row": None, "key": PARTITION, "reason": f"cannot read source: {e}"})
        out["run"] = run.finish(WriteCounts(), failed=str(e))
        return out
    run.rows_read = b.rows_read
    run.rejects.extend(b.rejects + b.warnings)
    # a rejected row must not retire what an earlier load stored for it (D23 rule)
    full = not b.rejects
    counts = WriteCounts()
    with c.transaction(force_rollback=dry_run):
        for ent in TABLES:
            store._upsert(c, ent, _db_rows(ent, b.rows[ent.table]), counts, origin="ingest", run_id=run.id,
                          source_type=SOURCE_TYPE, full=full)
    out["run"] = run.finish(counts)
    out["summary"] = {t: len(rs) for t, rs in b.rows.items()}
    out["summary"]["invalidation"] = "on" if full else "off (rows were rejected)"
    shared = c.execute("SELECT count(*) AS n FROM kb.career_signal WHERE signal_id = ANY(%s)",
                       ([a.activity_id for a in b.rows[ACTIVITY.table] if a.kind == "por"]
                        + [i.signal_id for i in b.rows[INTEREST.table]],)).fetchone()["n"]
    out["summary"]["joins_career_signal"] = shared
    if counts.changed:
        # one change event per run per scope (CLAUDE.md 9.2); emitted once backend/ has a bus
        out["kb_rebuilt"] = {"partition": PARTITION, "by_table": counts.by_table}
    return out


def _rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(REPO).as_posix()
    except ValueError:
        return str(p)


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url
    from backend.app.db.migrate import migrate

    ap = argparse.ArgumentParser(prog="backend.app.ingest.goal_mapping")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ld = sub.add_parser("load", help="load the goal-mapping workbook into Postgres")
    ld.add_argument("--dry-run", action="store_true")
    ld.add_argument("--no-migrate", action="store_true", help="do not apply pending migrations first")
    ld.add_argument("--warnings", type=int, default=10)
    a = ap.parse_args(argv)
    url = database_url()
    if not a.no_migrate:
        migrate(url)
    store = PgStore(url)
    try:
        out = load(store, dry_run=a.dry_run)
    finally:
        store.close()
    for p in out["missing"]:
        print(f"missing workbook (skipped): {p}")
        return 1
    r = out["run"]
    print(f"{PARTITION} run {r['run_id']} {r['status']}{' (dry run)' if a.dry_run else ''}: read {r['rows_read']}  "
          f"+{r['inserted']} ~{r['updated']} ={r['unchanged']} -{r['invalidated']} conflicts {r['conflicts']} "
          f"issues {r['rejected']}")
    for k, v in out["summary"].items():
        print(f"     {k}: {v}")
    for x in r["rejects"][:a.warnings]:
        print(f"     {'rejected ' + x['key'] + ' row ' + str(x['row']) if x['row'] else x['key']}: {x['reason']}")
    return 1 if r["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
