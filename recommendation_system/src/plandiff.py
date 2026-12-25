"""PlanDiff: exact deltas between two plan versions + plain-English trade-offs."""
from __future__ import annotations

from typing import Optional

from pydantic import Field

from .graph import KnowledgeGraph
from .models import Plan, _Model


class PlanDiff(_Model):
    from_version: Optional[int] = None
    to_version: int
    courses_added: list[dict] = Field(default_factory=list)
    courses_removed: list[dict] = Field(default_factory=list)
    courses_moved: list[dict] = Field(default_factory=list)
    open_courses_added: list[dict] = Field(default_factory=list)
    open_courses_removed: list[dict] = Field(default_factory=list)
    blocks_created: list[dict] = Field(default_factory=list)
    blocks_moved: list[dict] = Field(default_factory=list)
    blocks_cancelled: list[dict] = Field(default_factory=list)
    credit_load_delta: dict[str, int] = Field(default_factory=dict)
    weekly_minutes_delta: dict[str, int] = Field(default_factory=dict)
    carry_over_skills: list[str] = Field(default_factory=list)
    dropped_skills: list[str] = Field(default_factory=list)
    new_skills: list[str] = Field(default_factory=list)
    explanations: list[str] = Field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not any([self.courses_added, self.courses_removed, self.courses_moved,
                        self.open_courses_added, self.open_courses_removed, self.blocks_created,
                        self.blocks_moved, self.blocks_cancelled])


def _courses(plan: Optional[Plan]) -> dict[str, str]:
    if plan is None:
        return {}
    return {c.code: tp.term for tp in plan.semester_plan.terms for c in tp.courses}


def _open(plan: Optional[Plan]) -> dict[str, str]:
    if plan is None:
        return {}
    return {o.resource_id: tp.term for tp in plan.semester_plan.terms for o in tp.open_courses}


def _credits(plan: Optional[Plan]) -> dict[str, int]:
    if plan is None:
        return {}
    return {tp.term: tp.total_credits for tp in plan.semester_plan.terms}


def _calendar_items(plan: Optional[Plan]) -> list:
    """The items of the weeks written into the calendar: the later weeks are an outline placed again at every
    replan, so comparing them would report churn the student never sees. A plan saved before calendar weeks
    existed is all calendar (its horizon was two weeks)."""
    if plan is None or plan.weekly_plan is None:
        return []
    near = set(plan.weekly_plan.calendar_weeks)
    return [it for it in plan.weekly_plan.items if not near or it.week in near]


def _blocks(plan: Optional[Plan]) -> dict[tuple[str, str], dict]:
    out: dict[tuple[str, str], dict] = {}
    for it in _calendar_items(plan):
        key = (it.kind, it.ref_id)
        if key in out:  # chunked prep: keep earliest time, sum minutes
            out[key]["minutes"] += it.minutes
            continue
        out[key] = {"kind": it.kind, "ref_id": it.ref_id, "title": it.title,
                    "time": it.scheduled_time.isoformat(), "minutes": it.minutes, "stream": it.stream}
    return out


def _stream_minutes(plan: Optional[Plan]) -> dict[str, int]:
    out: dict[str, int] = {}
    for it in _calendar_items(plan):
        out[it.stream] = out.get(it.stream, 0) + it.minutes
    return out


def _goal_skills(graph: KnowledgeGraph, refs: list[str]) -> set[str]:
    out: set[str] = set()
    for r in refs:
        gp = graph.goal_profiles.get(r)
        if gp:
            out |= {q.skill_id for q in gp.requirements}
    return out


def compute_plan_diff(old: Optional[Plan], new: Plan, graph: KnowledgeGraph) -> PlanDiff:
    d = PlanDiff(from_version=old.plan_version if old else None, to_version=new.plan_version)
    oc, nc = _courses(old), _courses(new)
    for code in sorted(nc.keys() - oc.keys()):
        d.courses_added.append({"code": code, "term": nc[code]})
    for code in sorted(oc.keys() - nc.keys()):
        d.courses_removed.append({"code": code, "term": oc[code]})
    for code in sorted(oc.keys() & nc.keys()):
        if oc[code] != nc[code]:
            d.courses_moved.append({"code": code, "from_term": oc[code], "to_term": nc[code]})
    oo, no = _open(old), _open(new)
    d.open_courses_added = [{"resource_id": r, "term": no[r]} for r in sorted(no.keys() - oo.keys())]
    d.open_courses_removed = [{"resource_id": r, "term": oo[r]} for r in sorted(oo.keys() - no.keys())]

    ob, nb = _blocks(old), _blocks(new)
    d.blocks_created = [nb[k] for k in sorted(nb.keys() - ob.keys())]
    d.blocks_cancelled = [ob[k] for k in sorted(ob.keys() - nb.keys())]
    for k in sorted(ob.keys() & nb.keys()):
        if ob[k]["time"] != nb[k]["time"]:
            d.blocks_moved.append({**nb[k], "from_time": ob[k]["time"], "to_time": nb[k]["time"]})

    ocr, ncr = _credits(old), _credits(new)
    for term in sorted(ocr.keys() | ncr.keys()):
        delta = ncr.get(term, 0) - ocr.get(term, 0)
        if delta:
            d.credit_load_delta[term] = delta
    om, nm = _stream_minutes(old), _stream_minutes(new)
    for st in sorted(om.keys() | nm.keys()):
        delta = nm.get(st, 0) - om.get(st, 0)
        if delta:
            d.weekly_minutes_delta[st] = delta

    old_sk = _goal_skills(graph, old.active_goal_refs if old else [])
    new_sk = _goal_skills(graph, new.active_goal_refs)
    if old is not None and set(old.active_goal_refs) != set(new.active_goal_refs):
        d.carry_over_skills = sorted(old_sk & new_sk)
        d.dropped_skills = sorted(old_sk - new_sk)
        d.new_skills = sorted(new_sk - old_sk)
    d.explanations = _explain(d, graph)
    return d


def _name(graph: KnowledgeGraph, code: str) -> str:
    c = graph.courses.get(code)
    return f"{code} ({c.title})" if c else code


def _explain(d: PlanDiff, graph: KnowledgeGraph) -> list[str]:
    out: list[str] = []
    skill = lambda s: graph.skills[s].name if s in graph.skills else s  # noqa: E731
    if d.new_skills or d.dropped_skills:
        if d.carry_over_skills:
            out.append("Progress carries over on: " + ", ".join(skill(s) for s in d.carry_over_skills) + ".")
        if d.dropped_skills:
            # "No longer targeted: Engineering Mathematics" read as if degree maths were dropped (CHE_MBA_Y1 B4):
            # it is the goal's study that stops; degree courses change only where a course line below says so
            out.append("No longer targeted by your goal study: " + ", ".join(skill(s) for s in d.dropped_skills) +
                       " (degree courses on these stay unless listed below).")
        if d.new_skills:
            out.append("Newly targeted: " + ", ".join(skill(s) for s in d.new_skills) + ".")
    for c in d.courses_added:
        out.append(f"Added {_name(graph, c['code'])} in {c['term']}.")
    for c in d.courses_removed:
        out.append(f"Dropped {_name(graph, c['code'])} from {c['term']}.")
    for c in d.courses_moved:
        out.append(f"Moved {_name(graph, c['code'])} from {c['from_term']} to {c['to_term']}.")
    for o in d.open_courses_added:
        out.append(f"Enrol in open course {o['resource_id']} during {o['term']}.")
    for o in d.open_courses_removed:
        out.append(f"Open course {o['resource_id']} is no longer recommended.")
    for term, delta in d.credit_load_delta.items():
        out.append(f"{term} credit load {'rises' if delta > 0 else 'falls'} by {abs(delta)} credit{'s' if abs(delta) != 1 else ''}.")
    for st, delta in d.weekly_minutes_delta.items():
        out.append(f"{st} study time over the next two weeks {'increases' if delta > 0 else 'decreases'} "
                   f"by {abs(delta)} min.")
    if d.blocks_created or d.blocks_moved or d.blocks_cancelled:
        out.append(f"Calendar: {len(d.blocks_created)} study blocks created, {len(d.blocks_moved)} moved, "
                   f"{len(d.blocks_cancelled)} cancelled.")
    if not out:
        out.append("No changes to the plan.")
    return out
