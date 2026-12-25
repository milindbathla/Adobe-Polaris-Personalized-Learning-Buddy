"""Bounded relational graph search over the KB (V2 relation_path, docs/ARCHITECTURE_V2.md).

"How is CHE212 related to my GATE goal?", "what links eigenvalues to control systems?": the answer is a short path
of typed relations between two resolved entities. The relations already exist as SQL rows the chat role can read;
this module walks them, it stores nothing.

Edges (``a --kind--> b``), each tagged explicit or inferred and carrying its provenance:

    course  --requires-->  course   kb.v_course_card.prereq_edges (catalogue)              explicit
    course  --builds--->   skill    kb.v_course_skill                                      explicit when the basis is
                                                                                           the engine KB or a workbook,
                                                                                           or the rubric row is
                                                                                           'explicit'; else inferred
    topic   --teaches-->   skill    kb.v_topic.teaches                                     explicit
    topic   --part_of-->   course|goal  kb.v_topic owner                                   explicit
    goal    --needs---->   skill    kb.v_goal.requirements                                 explicit
    lecture --covers--->   topic    kb.nptel_topic_link (embedding match)                  inferred
    lecture --builds--->   skill    kb.nptel_lecture_skill                                 inferred (admin: explicit)

Bounds (``retrieval.graph``): at most ``max_hops`` edges, at most ``max_nodes`` nodes visited, ``fanout`` neighbours
per node and edge kind (strongest first). The search is a bidirectional breadth-first search, so a 3-hop path costs
about two levels from each side instead of three from one. Cycle detection: a node is visited once per side; an
edge back into a visited node is skipped and counted (``cycles_skipped``), so a prerequisite loop in the catalogue
cannot make the walk revisit nodes. Every query is parameterised and read-only.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional

from . import config

DEFAULTS = {"max_hops": 3, "max_nodes": 50, "fanout": 12, "max_paths": 2}
EXPLICIT_SKILL_BASIS = {"engine", "workbook"}


def cfg(key: str) -> Any:
    try:
        return config.get(f"graph.{key}")
    except Exception:  # noqa: BLE001
        return DEFAULTS[key]


@dataclass(frozen=True)
class Edge:
    a: str            # the relation reads "a kind b" ("course:CHE212 builds skill:sk_heat_transfer")
    b: str
    kind: str
    explicit: bool
    weight: float = 1.0
    source: str = ""  # the table the row came from

    def other(self, n: str) -> str:
        return self.b if n == self.a else self.a


@dataclass
class GraphResult:
    paths: list[list[Edge]] = field(default_factory=list)
    nodes: list[str] = field(default_factory=list)   # in the order the path uses them, first path first
    labels: dict[str, str] = field(default_factory=dict)
    trace: dict[str, Any] = field(default_factory=dict)


def _kind(ref: str) -> str:
    return ref.split(":", 1)[0]


def _id(ref: str) -> str:
    return ref.split(":", 1)[1]


def _top(rows: list[dict[str, Any]], fanout: int) -> list[dict[str, Any]]:
    """At most ``fanout`` rows per (src, kind), strongest first."""
    rows = sorted(rows, key=lambda r: -float(r.get("w") or 0))
    seen: dict[tuple[str, str], int] = {}
    out = []
    for r in rows:
        k = (r["src"], r.get("kind", ""))
        if seen.get(k, 0) < fanout:
            seen[k] = seen.get(k, 0) + 1
            out.append(r)
    return out


def _q(reader: Any, sql: str, params: Any) -> list[dict[str, Any]]:
    rows, _ = reader.rows(sql, params)
    return rows


def neighbours(reader: Any, refs: list[str], fanout: int, errors: list[str]) -> list[Edge]:
    """Every edge touching one of ``refs``, at most ``fanout`` per node and edge kind."""
    by: dict[str, list[str]] = {}
    for r in refs:
        by.setdefault(_kind(r), []).append(_id(r))
    edges: list[Edge] = []

    def run(name: str, sql: str, params: Any, make: Any) -> None:
        try:
            for r in _top(_q(reader, sql, params), fanout):
                e = make(r)
                if e is not None:
                    edges.append(e)
        except Exception as ex:  # noqa: BLE001  one failing relation does not lose the others
            errors.append(f"{name}: {type(ex).__name__}")
            try:
                reader.conn().rollback()
            except Exception:  # noqa: BLE001
                pass

    F = fanout
    if "course" in by:
        ids = by["course"]
        run("prereqs", "SELECT code AS src, 'req' AS kind, e->>'code' AS dst, 1.0 AS w FROM kb.v_course_card, "
            "jsonb_array_elements(coalesce(prereq_edges, '[]'::jsonb)) e WHERE code = ANY(%s)", (ids,),
            lambda r: Edge(f"course:{r['src']}", f"course:{r['dst'].split('/')[0].strip()}", "requires", True,
                           1.0, "kb.v_course_card.prereq_edges") if r.get("dst") else None)
        run("required_by", "SELECT e->>'code' AS src, 'reqby' AS kind, code AS dst, 1.0 AS w FROM kb.v_course_card, "
            "jsonb_array_elements(coalesce(prereq_edges, '[]'::jsonb)) e WHERE e->>'code' = ANY(%s)", (ids,),
            lambda r: Edge(f"course:{r['dst']}", f"course:{r['src']}", "requires", True, 1.0,
                           "kb.v_course_card.prereq_edges"))
        run("course_skills", "SELECT course_code AS src, 'cs' AS kind, skill_id AS dst, coalesce(weight, 0) AS w, "
            "basis, status FROM kb.v_course_skill WHERE course_code = ANY(%s)", (ids,),
            lambda r: Edge(f"course:{r['src']}", f"skill:{r['dst']}", "builds",
                           r.get("basis") in EXPLICIT_SKILL_BASIS or r.get("status") == "explicit",
                           float(r["w"] or 0), "kb.v_course_skill"))
        run("course_topics", "SELECT owner_id AS src, 'ct' AS kind, topic_id AS dst, 1.0 AS w FROM kb.v_topic "
            "WHERE owner_kind = 'course' AND owner_id = ANY(%s)", (ids,),
            lambda r: Edge(f"topic:{r['dst']}", f"course:{r['src']}", "part_of", True, 1.0, "kb.v_topic"))
    if "skill" in by:
        ids = by["skill"]
        run("skill_courses", "SELECT skill_id AS src, 'sc' AS kind, course_code AS dst, coalesce(weight, 0) AS w, "
            "basis, status FROM kb.v_course_skill WHERE skill_id = ANY(%s)", (ids,),
            lambda r: Edge(f"course:{r['dst']}", f"skill:{r['src']}", "builds",
                           r.get("basis") in EXPLICIT_SKILL_BASIS or r.get("status") == "explicit",
                           float(r["w"] or 0), "kb.v_course_skill"))
        run("skill_topics", "SELECT t->>'skill_id' AS src, 'st' AS kind, topic_id AS dst, "
            "coalesce((t->>'weight')::float, 0) AS w FROM kb.v_topic, jsonb_array_elements(coalesce(teaches, "
            "'[]'::jsonb)) t WHERE t->>'skill_id' = ANY(%s)", (ids,),
            lambda r: Edge(f"topic:{r['dst']}", f"skill:{r['src']}", "teaches", True, float(r["w"] or 0),
                           "kb.v_topic.teaches"))
        run("skill_goals", "SELECT q->>'skill_id' AS src, 'sg' AS kind, goal_id AS dst, "
            "CASE WHEN (q->>'essential')::boolean THEN 1.0 ELSE 0.5 END AS w FROM kb.v_goal, "
            "jsonb_array_elements(coalesce(requirements, '[]'::jsonb)) q WHERE q->>'skill_id' = ANY(%s)", (ids,),
            lambda r: Edge(f"goal:{r['dst']}", f"skill:{r['src']}", "needs", True, float(r["w"]),
                           "kb.v_goal.requirements"))
        run("skill_lectures", "SELECT skill_id AS src, 'sl' AS kind, course_id || '#' || lecture_number AS dst, "
            "coverage_weight AS w, mapping_source FROM kb.nptel_lecture_skill WHERE skill_id = ANY(%s)", (ids,),
            lambda r: Edge(f"lecture:{r['dst']}", f"skill:{r['src']}", "builds", r.get("mapping_source") == "admin",
                           float(r["w"] or 0), "kb.nptel_lecture_skill"))
    if "topic" in by:
        ids = by["topic"]
        run("topic_skills", "SELECT topic_id AS src, 'ts' AS kind, t->>'skill_id' AS dst, "
            "coalesce((t->>'weight')::float, 0) AS w FROM kb.v_topic, jsonb_array_elements(coalesce(teaches, "
            "'[]'::jsonb)) t WHERE topic_id = ANY(%s)", (ids,),
            lambda r: Edge(f"topic:{r['src']}", f"skill:{r['dst']}", "teaches", True, float(r["w"] or 0),
                           "kb.v_topic.teaches") if r.get("dst") else None)
        run("topic_owner", "SELECT topic_id AS src, 'to' AS kind, owner_kind || ':' || owner_id AS dst, 1.0 AS w "
            "FROM kb.v_topic WHERE topic_id = ANY(%s) AND owner_kind IN ('course', 'goal')", (ids,),
            lambda r: Edge(f"topic:{r['src']}", r["dst"], "part_of", True, 1.0, "kb.v_topic"))
        run("topic_lectures", "SELECT topic_id AS src, 'tl' AS kind, course_id || '#' || lecture_number AS dst, "
            "score AS w FROM kb.nptel_topic_link WHERE topic_id = ANY(%s)", (ids,),
            lambda r: Edge(f"lecture:{r['dst']}", f"topic:{r['src']}", "covers", False, float(r["w"] or 0),
                           "kb.nptel_topic_link"))
    if "goal" in by:
        ids = by["goal"]
        run("goal_skills", "SELECT goal_id AS src, 'gs' AS kind, q->>'skill_id' AS dst, "
            "CASE WHEN (q->>'essential')::boolean THEN 1.0 ELSE 0.5 END AS w FROM kb.v_goal, "
            "jsonb_array_elements(coalesce(requirements, '[]'::jsonb)) q WHERE goal_id = ANY(%s)", (ids,),
            lambda r: Edge(f"goal:{r['src']}", f"skill:{r['dst']}", "needs", True, float(r["w"]),
                           "kb.v_goal.requirements") if r.get("dst") else None)
        run("goal_topics", "SELECT owner_id AS src, 'gt' AS kind, topic_id AS dst, 1.0 AS w FROM kb.v_topic "
            "WHERE owner_kind = 'goal' AND owner_id = ANY(%s)", (ids,),
            lambda r: Edge(f"topic:{r['dst']}", f"goal:{r['src']}", "part_of", True, 1.0, "kb.v_topic"))
    if "lecture" in by:
        pairs = [(i.split("#")[0], int(i.split("#")[1])) for i in by["lecture"] if "#" in i]
        keys = [f"{c}#{n}" for c, n in pairs]
        run("lecture_topics", "SELECT course_id || '#' || lecture_number AS src, 'lt' AS kind, topic_id AS dst, "
            "score AS w FROM kb.nptel_topic_link WHERE course_id || '#' || lecture_number = ANY(%s)", (keys,),
            lambda r: Edge(f"lecture:{r['src']}", f"topic:{r['dst']}", "covers", False, float(r["w"] or 0),
                           "kb.nptel_topic_link"))
        run("lecture_skills", "SELECT course_id || '#' || lecture_number AS src, 'ls' AS kind, skill_id AS dst, "
            "coverage_weight AS w, mapping_source FROM kb.nptel_lecture_skill "
            "WHERE course_id || '#' || lecture_number = ANY(%s)", (keys,),
            lambda r: Edge(f"lecture:{r['src']}", f"skill:{r['dst']}", "builds", r.get("mapping_source") == "admin",
                           float(r["w"] or 0), "kb.nptel_lecture_skill"))
    return edges


def find_paths(reader: Any, start: str, goal: str, *, max_hops: Optional[int] = None,
               max_nodes: Optional[int] = None, fanout: Optional[int] = None,
               max_paths: Optional[int] = None) -> GraphResult:
    """Shortest typed paths between two entity refs, bounded. Empty ``paths`` when none within the bounds."""
    H = int(max_hops or cfg("max_hops"))
    N = int(max_nodes or cfg("max_nodes"))
    F = int(fanout or cfg("fanout"))
    P = int(max_paths or cfg("max_paths"))
    t0 = time.perf_counter()
    res = GraphResult(trace={"start": start, "goal": goal, "max_hops": H, "max_nodes": N, "fanout": F,
                             "levels": [], "cycles_skipped": 0, "errors": [], "stopped": None})
    if start == goal:
        res.trace["stopped"] = "same entity"
        return res
    # parent[side][node] = (previous node, edge) ; depth[side][node]
    parent: list[dict[str, Optional[tuple[str, Edge]]]] = [{start: None}, {goal: None}]
    depth: list[dict[str, int]] = [{start: 0}, {goal: 0}]
    frontier: list[list[str]] = [[start], [goal]]
    meets: list[str] = []
    while not meets:
        da = max(depth[0].values())
        db = max(depth[1].values())
        if da + db >= H:
            res.trace["stopped"] = "max_hops"
            break
        if len(depth[0]) + len(depth[1]) >= N:
            res.trace["stopped"] = "max_nodes"
            break
        # expand the smaller frontier (the usual bidirectional rule); an empty one cannot grow
        side = 0 if (len(frontier[0]) <= len(frontier[1]) and frontier[0]) or not frontier[1] else 1
        if not frontier[side]:
            res.trace["stopped"] = "exhausted"
            break
        edges = neighbours(reader, frontier[side], F, res.trace["errors"])
        nxt: list[str] = []
        added = 0
        for e in edges:
            for u in (e.a, e.b):
                if u not in frontier[side]:
                    continue
                v = e.other(u)
                if v in depth[side]:
                    res.trace["cycles_skipped"] += 1  # already reached from this side: a cycle or a parallel edge
                    continue
                if len(depth[0]) + len(depth[1]) >= N:
                    res.trace["stopped"] = "max_nodes"
                    break
                depth[side][v] = depth[side][u] + 1
                parent[side][v] = (u, e)
                nxt.append(v)
                added += 1
                if v in depth[1 - side]:
                    meets.append(v)
        res.trace["levels"].append({"side": "start" if side == 0 else "goal", "expanded": len(frontier[side]),
                                    "edges": len(edges), "added": added})
        frontier[side] = nxt
        if res.trace["stopped"] == "max_nodes":
            break
    res.trace["visited"] = len(depth[0]) + len(depth[1])
    for m in meets[:P]:
        path: list[Edge] = []
        n = m
        while parent[0].get(n) is not None:
            prev, e = parent[0][n]  # type: ignore[misc]
            path.insert(0, e)
            n = prev
        n = m
        while parent[1].get(n) is not None:
            prev, e = parent[1][n]  # type: ignore[misc]
            path.append(e)
            n = prev
        if len(path) <= H:
            res.paths.append(path)
    order: list[str] = []
    for p in res.paths:
        cur = start
        order.append(cur)
        for e in p:
            cur = e.other(cur)
            order.append(cur)
    res.nodes = list(dict.fromkeys(order))
    res.labels = labels(reader, res.nodes, res.trace["errors"])
    res.trace["ms"] = round((time.perf_counter() - t0) * 1000, 1)
    res.trace["paths"] = [[(e.a, e.kind, e.b, "explicit" if e.explicit else "inferred") for e in p] for p in res.paths]
    return res


LABEL_SQL = {
    "course": "SELECT code AS id, code || ' ' || coalesce(title, '') AS label FROM kb.v_course_card WHERE code = ANY(%s)",
    "skill": "SELECT skill_id AS id, name AS label FROM kb.v_skill WHERE skill_id = ANY(%s)",
    "topic": "SELECT topic_id AS id, title AS label FROM kb.v_topic WHERE topic_id = ANY(%s)",
    "goal": "SELECT goal_id AS id, name AS label FROM kb.v_goal WHERE goal_id = ANY(%s)",
    "lecture": "SELECT material_id AS id, 'Lecture ' || lecture_number || ' of ' || course_title || ': ' || title "
               "AS label FROM kb.v_material WHERE material_id = ANY(%s)",
}


def labels(reader: Any, refs: list[str], errors: list[str]) -> dict[str, str]:
    by: dict[str, list[str]] = {}
    for r in refs:
        by.setdefault(_kind(r), []).append(_id(r))
    out: dict[str, str] = {}
    for k, ids in by.items():
        sql = LABEL_SQL.get(k)
        if not sql:
            continue
        try:
            for row in _q(reader, sql, (ids,)):
                out[f"{k}:{row['id']}"] = str(row["label"]).strip()
        except Exception as ex:  # noqa: BLE001  a label is cosmetic: fall back to the id
            errors.append(f"labels {k}: {type(ex).__name__}")
            try:
                reader.conn().rollback()
            except Exception:  # noqa: BLE001
                pass
    return out


VERB = {"requires": "requires", "builds": "builds", "teaches": "teaches", "part_of": "is part of", "needs": "needs",
        "covers": "covers"}


def render(path: list[Edge], start: str, labels_: dict[str, str]) -> str:
    """'CHE212 Heat Transfer builds Heat transfer (stated); Heat transfer is needed by GATE (stated)'."""
    parts = []
    for e in path:
        how = "stated in the catalogue" if e.explicit else "inferred by matching"
        parts.append(f"{labels_.get(e.a, _id(e.a))} {VERB.get(e.kind, e.kind)} {labels_.get(e.b, _id(e.b))} ({how})")
    return "; ".join(parts) + "."
