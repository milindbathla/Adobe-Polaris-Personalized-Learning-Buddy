"""Engine-KB records derived from the ingested partitions (decision D30).

The recommender's own tables (``kb.course``, ``kb.skill``, ``kb.topic``, ``kb.goal_profile``, ``kb.resource`` ...)
stay the engine KB. Five partitions that were ingested after the engine was built are turned into engine records
at read time, deterministically and without any network call:

  workbook_goals    (0002) each goal workbook goal becomes a GoalProfile; its topics become Topics teaching a
                    non-course skill (``kb.noncourse_skill``) plus the sk_* skills the topic links to; strength-5
                    edges (the hard groups) become topic prerequisites; the topic's listed resources become
                    Resources (video / article / guided course) or PracticeItems. A goal merged into an engine
                    goal (``merged_into``) has no profile of its own; a merge group pointing at a survey goal code
                    (``survey:<code>``) becomes that survey goal's profile.
  placement_tracks  (0003) a placement track with no engine goal (``goal_profile_ids`` empty) becomes a GoalProfile
                    ``track:<id>`` over the skills its vocabulary maps to sk_* (``kb_skill_id``); core skills are
                    essential.
  nptel_lectures    (0011 + 0012) a lecture linked to a topic in ``kb.nptel_topic_link`` becomes a VIDEO Resource
                    covering that topic, so G3 schedules real lectures.
  course_skills     (0004) the central course -> skill map's own skills (cs_*) become COURSE skills, so the
                    assessment engine can test every mapped catalogue course (D33). No topics, no goals.
  nptel_approved_courses  (0013) a course on the pre-approved MOOC / NPTEL list that covers engine topics
                    (``kb.nptel_course_topic``) becomes a credit-eligible COURSE resource: G2 proposes it and the
                    semester solver can count it towards the open-elective slot (rule NPTEL_OE_SUBSTITUTE). Its
                    credits are the list's institute credits scaled by the rulebook's ``credit_unit_factor``.
  minor_courses     (0018 + 0004 + 0015) a course a Minor lists (``kb.minor_course``, resolved) that the engine KB
                    does not have becomes an engine Course from its catalogue row (``kb.catalogue_course``), as an
                    open elective, with one topic teaching the sk_* skills the central course -> skill map gives it,
                    so the planner can place the Minor's own courses (journey P11). Offered terms come from
                    ``kb.offering``; a hard prerequisite counts only when it names an engine or promoted course
                    (others are pending references).

Every derived record carries ``kb_source`` (an extra field): PgStore.write_kb never writes these back, so the
engine tables keep only what was loaded into them. A reference to a skill or topic the KB does not have is dropped
and counted in the report as a pending reference (CLAUDE.md 9.1), never an integrity error.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

import yaml

from .models import (Course, GoalProfile, GoalRequirement, PracticeItem, Resource, Skill, Teach, Topic,
                     TopicCover)

THRESHOLDS = Path(__file__).resolve().parents[2] / "config" / "thresholds.yaml"
SOURCE_TABLES = {
    "workbook_goals": ("kb.workbook_goal", "kb.workbook_topic", "kb.workbook_edge", "kb.topic_skill_mapping",
                       "kb.noncourse_skill"),
    "placement_tracks": ("kb.placement_role_track", "kb.placement_track_skill", "kb.placement_skill_vocab"),
    "nptel_lectures": ("kb.nptel_lecture", "kb.nptel_course"),
    "nptel_approved_courses": ("kb.nptel_approved_course",),
    "course_skills": ("kb.course_skill", "kb.course_skill_mapping"),
    "minor_courses": ("kb.minor", "kb.minor_course", "kb.catalogue_course", "kb.catalogue_prereq", "kb.offering",
                      "kb.course_skill_mapping"),
}
RESOURCE_FORMAT = {"video": "VIDEO", "article": "READING", "guided_course": "LECTURE"}


@lru_cache(maxsize=1)
def settings() -> dict[str, Any]:
    """``recommender.kb_sources`` from config/thresholds.yaml (CLAUDE.md 5)."""
    return yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))["recommender"]["kb_sources"]


def course_topic_hours(credits: float) -> float:
    """Study hours of a course-wide topic (a course whose topics are not broken out yet), set at ingest."""
    return round(float(credits) * float(settings()["course_topic_study_hours_per_credit"]), 1)


def prep_hours(study_hours: float) -> float:
    """Hours to revise a topic or prepare for an exam on it: a share of learning it from scratch, set at ingest."""
    return round(float(study_hours) * float(settings()["topic_prep_share"]), 2)


@dataclass
class Derived:
    courses: list[Course] = field(default_factory=list)
    skills: list[Skill] = field(default_factory=list)
    topics: list[Topic] = field(default_factory=list)
    goal_profiles: list[GoalProfile] = field(default_factory=list)
    resources: list[Resource] = field(default_factory=list)
    practice_items: list[PracticeItem] = field(default_factory=list)
    report: dict[str, dict[str, Any]] = field(default_factory=dict)


def _tag(model: Any, source: str) -> Any:
    setattr(model, "kb_source", source)  # extra="allow": kept on the model, dropped by write_kb
    return model


def _acyclic(prereqs: dict[str, list[str]]) -> int:
    """Drop prerequisite edges that close a cycle (the engine rejects a cyclic topic graph). Returns how many."""
    dropped = 0
    state: dict[str, int] = {}

    def visit(n: str) -> None:
        nonlocal dropped
        state[n] = 1
        for m in list(prereqs.get(n, [])):
            if state.get(m) == 1:
                prereqs[n].remove(m)
                dropped += 1
            elif m in prereqs and state.get(m) is None:
                visit(m)
        state[n] = 2

    for n in sorted(prereqs):
        if state.get(n) is None:
            visit(n)
    return dropped


# ---------------------------------------------------------------------------------------------- workbook goals
def _owner(g: dict[str, Any], live: set[str], engine_goals: set[str]) -> Optional[str]:
    """The goal profile a workbook goal's topics count towards. ``merged_into`` (sources.json goal_merges) names an
    engine goal (its curated profile stays as it is: None), a survey goal code ``survey:<code>`` that has no
    profile yet (the merge group becomes that profile), or another workbook goal."""
    m = g["merged_into"]
    if not m:
        return g["id"]
    if m in engine_goals:
        return None
    return m if m.startswith("survey:") or m in live else g["id"]


def workbook_goals(c: Any, known_skills: set[str], taken: set[str], engine_goals: set[str], cfg: dict[str, Any],
                   out: Derived) -> None:
    rep = out.report.setdefault("workbook_goals", {"goals": 0, "topics": 0, "skills": 0, "resources": 0,
                                                   "practice_items": 0, "prereq_edges": 0, "pending_references": 0,
                                                   "cycle_edges_dropped": 0, "merged_into_engine_goal": 0,
                                                   "skipped_goals": []})
    goals = c.execute("SELECT id, name, source_key, merged_into FROM kb.workbook_goal WHERE invalid_at IS NULL "
                      "ORDER BY ord, id").fetchall()
    if not goals:
        return
    live = {g["id"] for g in goals}
    owner = {g["id"]: _owner(g, live, engine_goals) for g in goals}
    g_merge = {g["id"]: g["merged_into"] for g in goals if g["merged_into"] in engine_goals}
    rep["merged_into_engine_goal"] = sum(1 for v in owner.values() if v is None)
    topics = c.execute("SELECT id, goal_id, title, scope, resources, study_hours, prep_hours FROM kb.workbook_topic WHERE invalid_at IS NULL "
                       "ORDER BY ord, id").fetchall()
    mapping = {r["topic_id"]: r for r in c.execute(
        "SELECT topic_id, noncourse_skill_id, course_links FROM kb.topic_skill_mapping WHERE invalid_at IS NULL")}
    nc_names = {r["id"]: r["name"] for r in c.execute(
        "SELECT id, name FROM kb.noncourse_skill WHERE invalid_at IS NULL")}
    edges = c.execute("SELECT prereq_topic_id, target_topic_id, strength FROM kb.workbook_edge WHERE invalid_at IS "
                      "NULL AND enabled AND strength >= %s ORDER BY ord, id",
                      (cfg["recommended_edge_strength"],)).fetchall()
    topic_ids = {t["id"] for t in topics if t["goal_id"] in owner and t["id"] not in taken}
    prereqs: dict[str, list[str]] = defaultdict(list)       # required (hard) and recommended edges together
    hard: set[str] = set()
    strong: set[tuple[str, str]] = set()
    for e in edges:
        a, b = e["prereq_topic_id"], e["target_topic_id"]
        if a in topic_ids and b in topic_ids and a != b:
            if e["strength"] >= cfg["hard_edge_strength"]:
                strong.add((a, b))
                hard |= {a, b}
            if a not in prereqs[b]:
                prereqs[b].append(a)
    rep["cycle_edges_dropped"] = _acyclic(prereqs)
    recommended = {b: [a for a in v if (a, b) not in strong] for b, v in prereqs.items()}
    prereqs = {b: [a for a in v if (a, b) in strong] for b, v in prereqs.items()}
    rep["prereq_edges"] = sum(len(v) for v in prereqs.values())
    rep["recommended_edges"] = sum(len(v) for v in recommended.values())

    reqs: dict[str, dict[str, GoalRequirement]] = defaultdict(dict)
    new_skills: dict[str, str] = {}
    minutes = cfg["resource_minutes"]
    for t in topics:
        if t["id"] not in topic_ids:
            continue
        m = mapping.get(t["id"])
        nc = m["noncourse_skill_id"] if m else None
        if not nc or nc not in nc_names:
            rep["pending_references"] += 1  # a topic with no mapped skill teaches nothing the gap engine sees
            continue
        if nc not in known_skills:
            new_skills[nc] = nc_names[nc]
        teaches = [Teach(skill_id=nc, target_level=cfg["target_level"], weight=1.0)]
        goal = owner[t["goal_id"]]  # None: merged into an engine goal; the topic still adds content for sk_* skills
        # a topic on a hard prerequisite path is essential for its goal; the rest are worth doing, not required
        if goal is not None:
            add_req(reqs[goal], nc, cfg["target_level"], t["id"] in hard)
        for link in (m["course_links"] or []):
            sk = link.get("skill_id")
            if sk not in known_skills:
                rep["pending_references"] += 1
                continue
            teaches.append(Teach(skill_id=sk, target_level=cfg["course_link_target_level"],
                                 weight=float(link.get("weight") or 0.5)))
            if goal is not None:
                add_req(reqs[goal], sk, cfg["course_link_target_level"], False)
        # intro stays False: the workbook does not mark intro material, and an intro flag lets SKIP_AHEAD drop a
        # topic because of a linked sk_* skill the student already has
        # the workbook gives no study time; its resources do: the topic takes as long as working through them
        res = [r for r in (t["resources"] or []) if (r.get("title") or "").strip()]
        hours = sum(cfg["practice_minutes"] if r.get("kind") == "practice" else minutes.get(r.get("kind"), 0)
                    for r in res) / 60
        if t.get("study_hours") is not None:  # stored on the topic, like kb.topic; the resources' time is the fallback
            hours = float(t["study_hours"])
        topic = _tag(Topic(id=t["id"], course_code=None, title=t["title"], teaches=teaches, study_hours=round(hours, 2),
                           prep_hours=float(t["prep_hours"]) if t.get("prep_hours") is not None else prep_hours(hours),
                           prereq_topics=prereqs.get(t["id"], []),
                           recommended_topics=recommended.get(t["id"], []), intro=False), "workbook_goals")
        # the goal profile the topic was written for (its own, a survey group, or the engine goal it merged into):
        # candidates use it so one goal's workbook material (a startup programme) is not offered for another goal
        # through a shared linked skill (journey P12)
        topic.workbook_goal = goal if goal is not None else g_merge.get(t["goal_id"])
        out.topics.append(topic)
        rep["topics"] += 1
        for i, r in enumerate(t["resources"] or []):
            kind, title = r.get("kind"), (r.get("title") or "").strip()
            if not title:
                continue
            rid = f"{t['id']}#r{i + 1}"
            extra = {"url": r.get("url"), "note": r.get("note"), "workbook_kind": kind}
            if kind == "practice":
                out.practice_items.append(_tag(PracticeItem(
                    id=rid, title=title, type="PROBLEM_SET", difficulty=2, time_limit_s=cfg["practice_minutes"] * 60,
                    quality=cfg["quality"], topic_ids=[t["id"]], skills_evaluated=[nc], **extra), "workbook_goals"))
                rep["practice_items"] += 1
            elif kind in RESOURCE_FORMAT:
                out.resources.append(_tag(Resource(
                    id=rid, title=title, provider="workbook", format=RESOURCE_FORMAT[kind],
                    duration_min=minutes[kind], difficulty=2, quality=cfg["quality"],
                    covers=[TopicCover(topic_id=t["id"], depth=cfg["target_level"])], **extra), "workbook_goals"))
                rep["resources"] += 1
    out.skills += [_tag(Skill(id=k, name=v, kind="NONCOURSE"), "workbook_goals") for k, v in sorted(new_skills.items())]
    rep["skills"] = len(new_skills)
    members: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for g in goals:
        if owner[g["id"]] is not None:
            members[owner[g["id"]]].append(g)
    for gid, group in members.items():
        if not reqs.get(gid):
            rep["skipped_goals"].append(gid)
            continue
        own = [g for g in group if g["id"] == gid]
        # a survey goal's profile is named after the workbook goals merged into it ("UPSC Civil Services / ...")
        name = own[0]["name"] if own else " / ".join(dict.fromkeys(g["name"] for g in group))
        out.goal_profiles.append(_tag(GoalProfile(
            id=gid, name=name, requirements=list(reqs[gid].values()),
            tags=["workbook", *dict.fromkeys(g["source_key"] for g in group)],
            workbook_goal_ids=[g["id"] for g in group]), "workbook_goals"))
        rep["goals"] += 1


def add_req(reqs: dict[str, GoalRequirement], skill: str, target: float, essential: bool) -> None:
    cur = reqs.get(skill)
    if cur is None:
        reqs[skill] = GoalRequirement(skill_id=skill, target_level=target, essential=essential)
    else:
        cur.target_level = max(cur.target_level, target)
        cur.essential = cur.essential or essential


# ---------------------------------------------------------------------------------------------- placement tracks
def placement_tracks(c: Any, known_skills: set[str], known_goals: set[str], cfg: dict[str, Any],
                     out: Derived) -> None:
    rep = out.report.setdefault("placement_tracks", {"goals": 0, "pending_references": 0, "skipped_tracks": [],
                                                     "covered_by_engine_goal": 0})
    vocab = {r["skill_tag"]: r["kb_skill_id"] for r in c.execute(
        "SELECT skill_tag, kb_skill_id FROM kb.placement_skill_vocab WHERE invalid_at IS NULL")}
    skills: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in c.execute("SELECT track_id, skill_tag, emphasis FROM kb.placement_track_skill WHERE invalid_at IS NULL "
                       "ORDER BY ord, track_id, skill_tag"):
        skills[r["track_id"]].append(r)
    for t in c.execute("SELECT track_id, family_id, track_name, goal_profile_ids FROM kb.placement_role_track "
                       "WHERE invalid_at IS NULL ORDER BY ord, track_id"):
        if any(g in known_goals for g in (t["goal_profile_ids"] or [])):
            rep["covered_by_engine_goal"] += 1  # the track already points at an engine goal: plan towards that
            continue
        reqs: dict[str, GoalRequirement] = {}
        for s in skills.get(t["track_id"], []):
            sk = vocab.get(s["skill_tag"]) or ""
            if sk not in known_skills:
                rep["pending_references"] += 1
                continue
            core = s["emphasis"] == "core"
            add_req(reqs, sk, cfg["core_target_level"] if core else cfg["supporting_target_level"], core)
        if sum(r.essential for r in reqs.values()) < cfg["min_core_skills"]:
            rep["skipped_tracks"].append(t["track_id"])
            continue
        out.goal_profiles.append(_tag(GoalProfile(id=f"track:{t['track_id']}", name=t["track_name"],
                                                  requirements=list(reqs.values()),
                                                  tags=["placement", t["family_id"] or ""]), "placement_tracks"))
        rep["goals"] += 1


# ---------------------------------------------------------------------------------------------- NPTEL lectures
def nptel_lectures(c: Any, known_topics: set[str], cfg: dict[str, Any], out: Derived) -> None:
    rep = out.report.setdefault("nptel_lectures", {"resources": 0, "links": 0, "topics_covered": 0,
                                                   "pending_references": 0})
    if c.execute("SELECT to_regclass('kb.nptel_topic_link') AS t").fetchone()["t"] is None:
        return  # migration 0012 not applied yet
    rows = c.execute(
        "SELECT k.course_id, k.lecture_number, k.topic_id, k.score, k.rank, l.title, l.duration_s, l.video_url, "
        "       n.title AS course_title "
        "  FROM kb.nptel_topic_link k "
        "  JOIN kb.nptel_lecture l ON l.course_id = k.course_id AND l.lecture_number = k.lecture_number "
        "       AND l.invalid_at IS NULL "
        "  JOIN kb.nptel_course n ON n.course_id = k.course_id AND n.invalid_at IS NULL "
        " WHERE k.score >= %s ORDER BY k.topic_id, k.rank", (cfg["min_score"],)).fetchall()
    best: dict[str, float] = {}
    kept: dict[str, int] = defaultdict(int)
    lectures: dict[str, dict[str, Any]] = {}
    for r in rows:
        tid = r["topic_id"]
        if tid not in known_topics:
            rep["pending_references"] += 1
            continue
        best.setdefault(tid, r["score"])
        if kept[tid] >= cfg["per_topic"] or (cfg["margin"] and best[tid] - r["score"] > cfg["margin"]):
            continue
        kept[tid] += 1
        rid = f"nptel:{r['course_id']}#{r['lecture_number']}"
        lec = lectures.setdefault(rid, {"row": r, "covers": []})
        lec["covers"].append(TopicCover(topic_id=tid, depth=cfg["depth"]))
        rep["links"] += 1
    for rid in sorted(lectures):
        r = lectures[rid]["row"]
        minutes = max(1, round(r["duration_s"] / 60)) if r["duration_s"] else cfg["default_minutes"]
        title = f"{r['course_title']} (NPTEL), lecture {r['lecture_number']}" + (f": {r['title']}" if r["title"] else "")
        out.resources.append(_tag(Resource(
            id=rid, title=title, provider="NPTEL", format="VIDEO", duration_min=minutes, difficulty=2,
            quality=cfg["quality"], covers=lectures[rid]["covers"], url=r["video_url"] or None,
            nptel_course_id=r["course_id"], lecture_number=r["lecture_number"]), "nptel_lectures"))
    rep["resources"] = len(lectures)
    rep["topics_covered"] = len(kept)


# ---------------------------------------------------------------------------------------------- approved courses
def nptel_approved_courses(c: Any, known_topics: set[str], credit_unit_factor: float, cfg: dict[str, Any],
                           out: Derived) -> None:
    rep = out.report.setdefault("nptel_approved_courses", {"courses": 0, "approved": 0, "no_covered_topic": 0,
                                                           "pending_references": 0})
    if c.execute("SELECT to_regclass('kb.nptel_approved_course') AS t").fetchone()["t"] is None:
        return  # migration 0013 not applied yet
    approved: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in c.execute("SELECT a.course_id, a.dept, a.title, a.hours, a.weeks, a.credits, a.slot_type, a.list_name, "
                       "       n.course_url "
                       "  FROM kb.nptel_approved_course a LEFT JOIN kb.nptel_course n "
                       "       ON n.course_id = a.course_id AND n.invalid_at IS NULL "
                       " WHERE a.invalid_at IS NULL ORDER BY a.ord, a.course_id, a.dept"):
        approved[r["course_id"]].append(r)
    rep["approved"] = len(approved)
    covers: dict[str, list[str]] = defaultdict(list)
    for r in c.execute("SELECT course_id, topic_id FROM kb.nptel_course_topic ORDER BY course_id, "
                       "greatest(best_score, course_score) DESC, topic_id"):
        if r["course_id"] not in approved:
            continue
        if r["topic_id"] in known_topics:
            covers[r["course_id"]].append(r["topic_id"])
        else:
            rep["pending_references"] += 1
    for cid, listings in approved.items():
        if not covers.get(cid):
            rep["no_covered_topic"] += 1  # approved, but teaches nothing the engine models: no gap can pull it
            continue
        a = listings[0]
        credits = max(1, round(a["credits"] / (credit_unit_factor or 1.0)))
        out.resources.append(_tag(Resource(
            id=f"nptel_course:{cid}", title=f"{a['title']} (NPTEL)", provider="NPTEL", format="COURSE",
            duration_min=max(60, (a["hours"] or 0) * 60), difficulty=3, credit_eligible=True, credits=credits,
            quality=cfg["quality"], covers=[TopicCover(topic_id=t, depth=cfg["depth"]) for t in covers[cid]],
            slot_type=a["slot_type"], institute_credits=a["credits"], weeks=a["weeks"], hours=a["hours"],
            approved_depts=[x["dept"] for x in listings], approved_list=a["list_name"],
            url=a["course_url"] or None), "nptel_approved_courses"))
        rep["courses"] += 1


# ---------------------------------------------------------------------------------------------- minor courses
def minor_courses(c: Any, known_courses: set[str], known_skills: set[str], credit_unit_factor: float,
                  cfg: dict[str, Any], out: Derived) -> None:
    rep = out.report.setdefault("minor_courses", {"courses": 0, "listed": 0, "already_engine": 0,
                                                  "no_catalogue_row": 0, "no_skill": 0, "offered_assumed": 0,
                                                  "pending_prereqs": 0})
    need = ("kb.minor_course", "kb.catalogue_course")
    if any(c.execute("SELECT to_regclass(%s) AS t", (t,)).fetchone()["t"] is None for t in need):
        return  # migration 0018 not applied yet
    minors: dict[str, list[str]] = defaultdict(list)
    for r in c.execute("SELECT DISTINCT mc.course_code, mc.minor_id FROM kb.minor_course mc JOIN kb.minor m "
                       "ON m.minor_id = mc.minor_id AND m.invalid_at IS NULL WHERE mc.invalid_at IS NULL AND "
                       "mc.reference_status = 'resolved' ORDER BY mc.course_code, mc.minor_id"):
        minors[r["course_code"]].append(r["minor_id"])
    rep["listed"] = len(minors)
    todo = sorted(k for k in minors if k not in known_courses)
    rep["already_engine"] = len(minors) - len(todo)
    if not todo:
        return
    cat = {r["code"]: r for r in c.execute(
        "SELECT code, title, dept, credits, credits_total FROM kb.catalogue_course WHERE invalid_at IS NULL AND "
        "code = ANY(%s)", (todo,))}
    terms: dict[str, set[str]] = defaultdict(set)
    if c.execute("SELECT to_regclass('kb.offering') AS t").fetchone()["t"] is not None:
        for r in c.execute("SELECT DISTINCT coalesce(catalogue_code, code) AS code, parity FROM kb.offering WHERE "
                           "invalid_at IS NULL AND parity IN ('ODD', 'EVEN') AND coalesce(catalogue_code, code) = "
                           "ANY(%s)", (todo,)):
            terms[r["code"]].add(r["parity"])
    teach: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for r in c.execute("SELECT course_code, skill_id, weight FROM kb.course_skill_mapping WHERE invalid_at IS NULL "
                       "AND course_code = ANY(%s) ORDER BY course_code, weight DESC, skill_id", (todo,)):
        if r["skill_id"] in known_skills:
            teach[r["course_code"]].append((r["skill_id"], float(r["weight"] or 0.0)))
    hard: dict[str, list[str]] = defaultdict(list)
    if c.execute("SELECT to_regclass('kb.catalogue_prereq') AS t").fetchone()["t"] is not None:
        for r in c.execute("SELECT course_code, prereq_code FROM kb.catalogue_prereq WHERE invalid_at IS NULL AND "
                           "strength = 5 AND course_code = ANY(%s) ORDER BY course_code, prereq_code", (todo,)):
            hard[r["course_code"]].append(r["prereq_code"])
    def credits_of(code: str) -> Any:
        row = cat.get(code)
        if row is None:
            return None
        return row["credits_total"] or ((row["credits"] or {}).get("C") if isinstance(row["credits"], dict) else None)

    # decided before any prerequisite is kept: a prerequisite must name a course that really becomes one
    placeable = set(known_courses) | {k for k in todo if credits_of(k)}
    for code in todo:
        row, cr = cat.get(code), credits_of(code)
        if row is None or not cr:
            rep["no_catalogue_row"] += 1  # the Minor names a course the catalogue does not list (or gives no credits)
            continue
        pre = [p for p in hard.get(code, []) if p in placeable and p != code]
        rep["pending_prereqs"] += len(hard.get(code, [])) - len(pre)
        offered = sorted(terms.get(code) or [])
        if not offered:
            offered = ["ODD", "EVEN"]
            rep["offered_assumed"] += 1
        expr = ({"AND": pre} if len(pre) > 1 else pre[0]) if pre else None
        course = _tag(Course(code=code, title=row["title"], dept=row["dept"] or "",
                             credits=max(1, round(float(cr) / (credit_unit_factor or 1.0))), type=cfg["slot_type"],
                             offered_in=offered, prereq_expr=expr), "minor_courses")
        course.earliest_semester = cfg["earliest_semester"]  # the solver reads it like a KB course's extra field
        course.minor_ids = minors[code]
        course.offered_in_assumed = not terms.get(code)
        out.courses.append(course)
        rep["courses"] += 1
        # engine skills (sk_*) first: goals and gaps are written in them; cs_* course skills only label the course
        skills = sorted(teach.get(code) or [], key=lambda kw: (not kw[0].startswith("sk_"), -kw[1], kw[0]))
        if not skills:
            rep["no_skill"] += 1  # placeable as an open elective, but no goal gap can pull it
            continue
        out.topics.append(_tag(Topic(id=f"minor:{code}", course_code=code, title=row["title"],
                                     study_hours=course_topic_hours(course.credits),
                                     prep_hours=prep_hours(course_topic_hours(course.credits)),
                                     teaches=[Teach(skill_id=k, target_level=cfg["target_level"],
                                                    weight=max(0.05, w)) for k, w in skills[:cfg["max_skills"]]]),
                               "minor_courses"))


# ---------------------------------------------------------------------------------------------- course skills
def course_skills(c: Any, known_skills: set[str], out: Derived) -> None:
    """The central course -> skill map's own skills (``cs_*``, kb.course_skill) that a course maps to, as engine
    skills of kind COURSE (D33). They carry no topics and no goal needs them, so planning does not change; they let
    the assessment engine test any mapped catalogue course and the recommender accept that evidence."""
    rep = out.report.setdefault("course_skills", {"skills": 0})
    rows = c.execute("SELECT s.id, s.name FROM kb.course_skill s WHERE s.invalid_at IS NULL AND EXISTS "
                     "(SELECT 1 FROM kb.course_skill_mapping m WHERE m.skill_id = s.id AND m.invalid_at IS NULL) "
                     "ORDER BY s.id").fetchall()
    for r in rows:
        if r["id"] not in known_skills:
            out.skills.append(_tag(Skill(id=r["id"], name=r["name"], kind="COURSE"), "course_skills"))
            rep["skills"] += 1


# ---------------------------------------------------------------------------------------------- assembly
def derive(c: Any, *, skills: set[str], topics: set[str], goals: set[str], resources: set[str],
           practice: set[str], content_topics: frozenset[str] = frozenset(), credit_unit_factor: float = 1.0,
           cfg: Optional[dict[str, Any]] = None, courses: frozenset[str] = frozenset()) -> Derived:
    """The derived records for an engine KB whose own ids are given; ids already taken are never redefined.
    ``content_topics``: topics the engine's own content already covers (for the coverage report only)."""
    cfg = cfg or settings()
    out = Derived()
    if cfg["workbook_goals"]["enabled"]:
        workbook_goals(c, skills, topics, goals, cfg["workbook_goals"], out)
        out.goal_profiles = [g for g in out.goal_profiles if g.id not in goals]
    if cfg.get("course_skills", {}).get("enabled"):
        course_skills(c, skills | {s.id for s in out.skills}, out)
    known_skills = skills | {s.id for s in out.skills}
    if cfg["placement_tracks"]["enabled"]:
        placement_tracks(c, known_skills, goals | {g.id for g in out.goal_profiles}, cfg["placement_tracks"], out)
    if cfg["nptel_lectures"]["enabled"]:
        nptel_lectures(c, topics | {t.id for t in out.topics}, cfg["nptel_lectures"], out)
    if cfg.get("nptel_approved_courses", {}).get("enabled"):
        nptel_approved_courses(c, topics | {t.id for t in out.topics}, credit_unit_factor,
                               cfg["nptel_approved_courses"], out)
    if cfg.get("minor_courses", {}).get("enabled"):
        minor_courses(c, set(courses), skills | {s.id for s in out.skills}, credit_unit_factor, cfg["minor_courses"],
                      out)
    out.resources = [r for r in out.resources if r.id not in resources]
    out.practice_items = [p for p in out.practice_items if p.id not in practice]
    out.report["coverage"] = coverage(out, content_topics)
    return out


def coverage(out: Derived, content_topics: frozenset[str]) -> dict[str, Any]:
    """Per derived goal: how many of its essential skills have a topic with something to schedule. A goal whose
    essential skills have none still gets a gap report, but no study items: that is a data gap, shown to the admin
    (coverage view, CLAUDE.md 9.1), not something the engine can fill."""
    covered = set(content_topics) | {cv.topic_id for r in out.resources for cv in r.covers} |         {t for p in out.practice_items for t in p.topic_ids}
    skill_ok = {tc.skill_id for t in out.topics if t.id in covered for tc in t.teaches}
    goals = {}
    for g in out.goal_profiles:
        ess = [r.skill_id for r in g.requirements if r.essential]
        goals[g.id] = {"essential": len(ess), "with_content": sum(1 for k in ess if k in skill_ok)}
    return {"goals": goals, "without_content": sorted(k for k, v in goals.items() if v["essential"] and
                                                      not v["with_content"])}


def fingerprint(c: Any, cfg: Optional[dict[str, Any]] = None, exists_cache: Optional[dict[str, bool]] = None) -> tuple:
    """Changes whenever a source row is added, edited (the history trigger bumps ``version``) or invalidated.

    ``exists_cache``: a caller-owned {table: exists} memo. Each lookup is a round trip (21 of them took ~3.6 s
    against a remote database on every KB load); a table created by a later migration is seen after a restart."""
    cfg = cfg or settings()
    def exists(t: str) -> bool:
        if exists_cache is not None and t in exists_cache:
            return exists_cache[t]
        ok = c.execute("SELECT to_regclass(%s) AS t", (t,)).fetchone()["t"] is not None
        if exists_cache is not None:
            exists_cache[t] = ok
        return ok

    tables = [t for name, ts in SOURCE_TABLES.items() if cfg.get(name, {}).get("enabled") for t in ts if exists(t)]
    parts = [f"(SELECT count(*) || ':' || coalesce(sum(version), 0) || ':' || count(invalid_at) FROM {t})"
             for t in tables]
    derived = [("nptel_lectures", "kb.nptel_topic_link"), ("nptel_approved_courses", "kb.nptel_course_topic")]
    for name, t in derived:  # rebuilt wholesale: row count and last build time change on any rebuild that differs
        if cfg.get(name, {}).get("enabled") and exists(t):
            parts.append(f"(SELECT count(*) || ':' || coalesce(max(built_at)::text, '') FROM {t})")
    if not parts:
        return ()
    row = c.execute("SELECT " + ", ".join(f"{p} AS p{i}" for i, p in enumerate(parts))).fetchone()
    return tuple(row.values()) + (repr(sorted(cfg.items())),)
