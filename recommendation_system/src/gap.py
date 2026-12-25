"""Skill gaps over the student's skill set (src/skill_set.py, D112).

    gap(k) = max(0, T_k - L_k) * e_k * w_stream(k)

The weighted gap only ranks which courses and material close what matters most (candidates, semester solver). Time
is not planned here: the weekly scheduler reads hours and dates from the skill object's topic list (src/skill_set.py).
Contributions come from active goals (GOAL_* streams), backlogs (BACKLOG), courses taken now or confirmed for a
later term (GRADUATION) and recently failed topics. A skill hit by several streams accumulates the contributions;
its dominant stream is the largest.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from .graph import KnowledgeGraph
from .models import Goals, Mastery, Profile, SkillSet
from .skill_set import skill_targets


@dataclass
class Contribution:
    stream: str
    goal_id: Optional[str]
    amount: float
    essential: bool
    due: Optional[date] = None
    start: Optional[date] = None


@dataclass
class GapEntry:
    skill_id: str
    target: float
    current: float
    contributions: list[Contribution] = field(default_factory=list)

    @property
    def raw_gap(self) -> float:
        return max(0.0, self.target - self.current)

    @property
    def due(self) -> Optional[date]:
        return min((c.due for c in self.contributions if c.due), default=None)

    @property
    def start(self) -> Optional[date]:
        return min((c.start for c in self.contributions if c.start), default=None)

    @property
    def gap(self) -> float:
        return round(sum(c.amount for c in self.contributions), 6)

    @property
    def dominant(self) -> Contribution:
        return sorted(self.contributions, key=lambda c: (-c.amount, c.stream, c.goal_id or ""))[0]

    @property
    def stream(self) -> str:
        return self.dominant.stream

    @property
    def goal_id(self) -> Optional[str]:
        return self.dominant.goal_id

    @property
    def essential(self) -> bool:
        return any(c.essential for c in self.contributions)

    def stream_share(self, stream: str) -> float:
        total = sum(c.amount for c in self.contributions)
        if total <= 0:
            return 0.0
        return sum(c.amount for c in self.contributions if c.stream == stream) / total

    def goal_for_stream(self, stream: str) -> Optional[str]:
        for c in sorted(self.contributions, key=lambda c: -c.amount):
            if c.stream == stream and c.goal_id:
                return c.goal_id
        return None


GapSet = dict[str, GapEntry]


class GapSetEngine:
    def __init__(self, graph: KnowledgeGraph):
        self.graph = graph
        self.rules = graph.rules
        self.warnings: list[str] = []

    def compute(self, profile: Profile, goals: Goals, mastery: Mastery, today: Optional[date] = None,
                skill_set: Optional[SkillSet] = None) -> GapSet:
        """``skill_set``: the courses the student confirmed for a later term."""
        gaps: GapSet = {}
        self.warnings = []
        targets = skill_targets(self.graph, profile, goals, skill_set, today)
        for b in profile.backlogs:  # reported, not dropped silently
            if b.code in self.graph.courses and not self.graph.course_skills(b.code):
                self.warnings.append(f"BACKLOG_WITHOUT_SKILL:{b.code}")
        for code in sorted(set(profile.current_courses) - profile.backlog_codes):
            if code not in self.graph.courses:
                self.warnings.append(f"CURRENT_COURSE_NOT_IN_KB:{code}")

        def add(skill_id: str, target: float, stream: str, goal_id, amount: float, essential: bool,
                due: Optional[date], start: Optional[date]):
            entry = gaps.get(skill_id)
            if entry is None:
                entry = gaps[skill_id] = GapEntry(skill_id=skill_id, target=target,
                                                  current=mastery.skill(skill_id).level_estimate)
            entry.target = max(entry.target, target)
            entry.contributions.append(Contribution(stream, goal_id, round(amount, 6), essential, due, start))

        for t in targets:
            current = mastery.skill(t.skill_id).level_estimate
            raw = max(0.0, t.target_level - current)
            if raw <= 0:
                continue
            w = goals.weight(t.stream)
            if t.source == "goal":
                e_k = 1.0 if t.essential else self.rules.optional_skill_factor
                add(t.skill_id, t.target_level, t.stream, t.ref, raw * e_k * w, t.essential, t.end, t.start)
                continue
            teach = self.graph.course_skills(t.ref)[t.skill_id]
            if t.source == "backlog":  # a narrow fail still needs the course passed
                missing = raw / t.target_level if t.target_level else 1.0
                amount = self.rules.backlog_gap_bonus * w * missing * teach.weight
            else:
                amount = raw * teach.weight * w
            add(t.skill_id, t.target_level, t.stream, None, amount, True, t.end, t.start)

        # recently failed topics (remediation): their skills join the gap set
        for tid in sorted(mastery.topics):
            tm = mastery.topics[tid]
            topic = self.graph.topics.get(tid)
            if not tm.recent_fail or topic is None:
                continue
            for teach in topic.teaches:
                raw = max(0.0, teach.target_level - mastery.skill(teach.skill_id).level_estimate)
                if raw <= 0:
                    continue
                if topic.course_code in profile.backlog_codes:
                    stream, gid = "BACKLOG", None
                elif teach.skill_id in gaps:
                    stream, gid = gaps[teach.skill_id].stream, gaps[teach.skill_id].goal_id
                else:
                    stream, gid = "GRADUATION", None
                add(teach.skill_id, teach.target_level, stream, gid,
                    raw * teach.weight * goals.weight(stream) * (1.0 - tm.p_mastery), True, None, today)
        return dict(sorted(gaps.items()))
