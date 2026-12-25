"""Per-goal prerequisite graph: waves, ranked ancestors and readiness (docs/assessment_non_course_evidence.md 3.5).

The rules are the workbooks' own Method rules, so our output can be checked against their Study flow sheet:
  - Hard (strength 5) edges carry a group. Same group on one target = OR (any option is enough); different groups =
    AND (each must be met).
  - Earliest hard wave: a root is 1; a target is the maximum over its Hard groups of (1 + the minimum wave among
    that group's options). Recommended / helpful edges do not delay it.
  - Suggested wave: longest-path depth over all enabled edges.
  - Ancestor strength: over all paths, the maximum of the path's minimum edge strength; hops: the shortest path at
    that strength. "required": on every hard route (intersection across a group's options, union across groups).
Computed once at ingest and stored; recomputed only on a re-ingest.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Iterable, Optional


@dataclass(frozen=True)
class GEdge:
    prereq: str
    target: str
    strength: int
    hard_group: Optional[str]


@dataclass
class TopicGraph:
    hard_wave: int
    suggested_wave: int
    hard_groups: list[list[str]]       # each inner list: interchangeable prerequisites (OR); the list is AND
    ancestors: list[dict]              # [{topic_id, strength, hops, required}] ranked


class Graph:
    def __init__(self, topics: Iterable[str], edges: Iterable[GEdge]):
        self.topics = list(dict.fromkeys(topics))
        self.cycles: list[GEdge] = []
        self.edges = self._acyclic([e for e in edges if e.prereq in set(self.topics) and e.target in set(self.topics)])
        self.preds: dict[str, list[GEdge]] = defaultdict(list)
        for e in self.edges:
            self.preds[e.target].append(e)
        self.groups: dict[str, list[list[str]]] = {}
        for t in self.topics:
            g: dict[str, list[str]] = {}
            for e in self.preds[t]:
                if e.strength == 5:
                    g.setdefault(e.hard_group or f"{e.prereq}->{t}", []).append(e.prereq)
            self.groups[t] = [sorted(v) for _, v in sorted(g.items())]
        self._hw: dict[str, int] = {}
        self._sw: dict[str, int] = {}
        self._req: dict[str, frozenset[str]] = {}

    def _acyclic(self, edges: list[GEdge]) -> list[GEdge]:
        """Drop edges that close a cycle (reported in ``cycles``); the workbooks promise an acyclic topic graph."""
        kept: list[GEdge] = []
        succ: dict[str, set[str]] = defaultdict(set)

        def reaches(a: str, b: str) -> bool:
            seen, q = {a}, deque([a])
            while q:
                u = q.popleft()
                if u == b:
                    return True
                for v in succ[u] - seen:
                    seen.add(v)
                    q.append(v)
            return False

        for e in sorted(edges, key=lambda x: -x.strength):  # keep stronger edges when a cycle must be broken
            if e.prereq == e.target or reaches(e.target, e.prereq):
                self.cycles.append(e)
                continue
            succ[e.prereq].add(e.target)
            kept.append(e)
        return kept

    def hard_wave(self, t: str) -> int:
        if t not in self._hw:
            self._hw[t] = max((1 + min(self.hard_wave(p) for p in grp) for grp in self.groups[t]), default=1)
        return self._hw[t]

    def suggested_wave(self, t: str) -> int:
        if t not in self._sw:
            self._sw[t] = 1 + max((self.suggested_wave(e.prereq) for e in self.preds[t]), default=0)
        return self._sw[t]

    def required(self, t: str) -> frozenset[str]:
        """Topics on every hard route to ``t``."""
        if t not in self._req:
            out: set[str] = set()
            for grp in self.groups[t]:
                out |= set.intersection(*({p} | self.required(p) for p in grp))
            self._req[t] = frozenset(out)
        return self._req[t]

    def ancestors(self, t: str) -> list[dict]:
        best: dict[str, tuple[int, int]] = {}
        for s in (5, 4, 3):  # strongest first: the first strength at which a node is reachable is its strength
            dist, q = {t: 0}, deque([t])
            while q:
                u = q.popleft()
                for e in self.preds[u]:
                    if e.strength >= s and e.prereq not in dist:
                        dist[e.prereq] = dist[u] + 1
                        q.append(e.prereq)
            for a, d in dist.items():
                if a != t and a not in best:
                    best[a] = (s, d)
        req = self.required(t)
        ranked = sorted(best.items(), key=lambda kv: (-kv[1][0], kv[0] not in req, kv[1][1], kv[0]))
        return [{"topic_id": a, "strength": s, "hops": h, "required": a in req} for a, (s, h) in ranked]

    def topic(self, t: str) -> TopicGraph:
        return TopicGraph(self.hard_wave(t), self.suggested_wave(t), self.groups[t], self.ancestors(t))


def ready(groups: list[list[str]], satisfied: set[str]) -> bool:
    """A target is ready when every Hard group has at least one satisfied option."""
    return all(any(p in satisfied for p in grp) for grp in groups)
