"""Phase 2: gap engine, generators and guardrails (UT-02..UT-04)."""
import pytest

from recommendation_system.src import candidates as C
from recommendation_system.src.models import SkillMastery, TopicMastery



def _media_and_practice(ctx):
    """Media and practice items on the gap topics: fixtures for the guardrails, which the weekly blocks share."""
    g, out = ctx.graph, []
    for t in C.gap_topics(ctx):
        for rid, depth in g.resources_by_topic.get(t, []):
            r = g.resources[rid]
            if r.format in C.MEDIA_FORMATS and r.duration_min <= ctx.rules.max_item_minutes:
                out.append(C._make(ctx, gen="G3", kind="media", ref_id=rid, title=r.title, minutes=r.duration_min,
                                   fmt=r.format, difficulty=r.difficulty, topic_ids=[c.topic_id for c in r.covers],
                                   skill_ids=g.topic_skills(t), gains=C._topic_gains(ctx, t, depth, "media"),
                                   quality=r.quality, is_intro=bool(r.intro or g.topics[t].intro)))
        for iid in g.practice_by_topic.get(t, []):
            it = g.practice[iid]
            out.append(C._make(ctx, gen="G4", kind="practice", ref_id=iid, title=it.title, minutes=5, fmt=it.type,
                               difficulty=it.difficulty, topic_ids=list(it.topic_ids),
                               skill_ids=list(it.skills_evaluated or g.topic_skills(t)),
                               gains=C._topic_gains(ctx, t, 3, "practice"), quality=it.quality,
                               is_intro=g.topics[t].intro))
    return [c for c in out if c]


def _cands(engine, st, now):
    gap = engine.stage_gap(st)
    ctx = engine.context(st, gap, now)
    gens = [c for g in C.GENERATORS for c in g(ctx)]
    return gap, C.apply_guardrails(ctx, gens + _media_and_practice(ctx))


def test_gap_set_calculation(engine, student):
    """UT-02: goal needs sk_dsa L3, student at 1.5 -> gap = 1.5 * e(1.0) * w(0.25)."""
    gap = engine.stage_gap(student)
    assert gap["sk_dsa"].raw_gap == pytest.approx(1.5)
    assert gap["sk_dsa"].gap == pytest.approx(1.5 * 1.0 * 0.25)
    assert gap["sk_dsa"].stream == "GOAL_PRIMARY"
    # optional skill gets e_k = 0.5: web dev target 2, current 0
    assert gap["sk_web_dev"].gap == pytest.approx(2 * 0.5 * 0.25)
    # backlog CHE213 adds 2.0 * w_backlog on each of its skills, scaled by the share still missing and the weight
    # the course gives the skill
    fm = gap["sk_fluid_mech"]
    weight = engine.graph.course_skills("CHE213")["sk_fluid_mech"].weight
    assert fm.contributions[0].amount == pytest.approx(2.0 * 0.25 * (fm.target - fm.current) / fm.target * weight)
    assert gap["sk_fluid_mech"].stream == "BACKLOG"
    # mastered / no-gap skills are absent
    assert "sk_programming" not in gap


def test_generators_cover_all_kinds(engine, student, now):
    _, res = _cands(engine, student, now)
    by_ref = {c.ref_id: c for c in res.kept}
    assert {"course", "open_course"} <= {c.kind for c in res.kept}
    # G2: credit-eligible NPTEL flagged as OE substitute
    assert "NPTEL_OE_SUBSTITUTE" in by_ref["res_nptel_dsa"].rule_ids
    # G1: backlog course carries BACKLOG stream
    assert by_ref["CHE213"].stream == "BACKLOG"


def test_candidate_drop_mastered(engine, student, now):
    """UT-03: content whose skills are all at p >= 0.85 is dropped."""
    student.mastery.skills["sk_dsa"] = SkillMastery(p_mastery=0.375)
    student.mastery.topics["t_binary_trees"] = TopicMastery(p_mastery=0.9)
    _, res = _cands(engine, student, now)
    dropped = {c.ref_id: why for c, why in res.dropped}
    assert dropped.get("itm_binary_tree_bfs") == "ALREADY_MASTERED"
    assert all("itm_binary_tree_bfs" != c.ref_id for c in res.kept)


def test_prerequisite_substitution(engine, student, now):
    """UT-04: graph algorithms need binary trees (p=0.45 < 0.6) -> swapped."""
    _, res = _cands(engine, student, now)
    dropped = {c.ref_id: why for c, why in res.dropped}
    assert dropped["vid_graph_bfs_dfs"] == "PREREQ_SUBSTITUTED"
    assert dropped["itm_graph_problems"] == "PREREQ_SUBSTITUTED"
    kept = {c.ref_id: c for c in res.kept}
    assert "vid_graph_bfs_dfs" not in kept
    sub = kept["itm_binary_tree_bfs"]
    assert "PREREQ_SUBSTITUTION" in sub.rule_ids and "PREREQ_FOR:t_graph_algos" in sub.rule_ids


def test_substitution_is_recursive(engine, student, now):
    """McCabe-Thiele -> weak VLE -> weak thermo laws: foundational items injected."""
    student.mastery.topics["t_mccabe_thiele"] = TopicMastery(p_mastery=0.2, recent_fail=True)
    _, res = _cands(engine, student, now)
    kept = {c.ref_id: c for c in res.kept}
    assert "PREREQ_FOR:t_vle" in kept["itm_thermo_problems"].rule_ids
    # targeted practice on the failed topic itself is kept
    assert "RECENT_FAIL_REMEDIATION" in kept["itm_mccabe_stage_calc"].rule_ids


def test_skip_ahead_drops_intro_items(engine, student, now):
    student.mastery.topics["t_arrays"] = TopicMastery(p_mastery=0.5)
    student.mastery.skills["sk_dsa"].p_mastery = 0.75
    _, res = _cands(engine, student, now)
    dropped = {c.ref_id: why for c, why in res.dropped}
    assert dropped.get("vid_arrays_intro") == "SKIP_AHEAD"


def test_sticky_rejection(engine, student, now):
    _, res = _cands(engine, student, now)
    dropped = {c.ref_id: why for c, why in res.dropped}
    assert dropped.get("vid_system_design") == "STICKY_REJECTION"
    student.preferences.rejected_items.append("CHE213")
    _, res = _cands(engine, student, now)
    assert "CHE213" not in {c.ref_id for c in res.kept}


def test_every_candidate_is_traceable(engine, student, now):
    _, res = _cands(engine, student, now)
    for c in res.kept:
        assert c.gap_skill and c.stream and isinstance(c.rule_ids, list), c.cand_id


def test_the_skill_object_carries_hours_and_due_dates(engine, student, now):
    """Goal skills are dated to the goal's target; every topic appears once, with hours."""
    from datetime import date
    student.goals.current()[0].target_date = date(2027, 8, 1)
    obj = engine.skill_object(student)
    assert next(e for e in obj.skills if e.skill_id == "sk_dsa").due == date(2027, 8, 1)
    tp = engine.topic_plan(student, now)
    ids = [j.topic_id for j in tp.jobs]
    assert len(ids) == len(set(ids)) and {"t_binary_trees", "t_graph_algos"} <= set(ids)
    assert tp.hours_by_skill["sk_dsa"] > 0 and all(j.minutes > 0 for j in tp.jobs)


def _task(key, hours, end, importance=1.0, start=None):
    from datetime import date
    from recommendation_system.src.weekly_scheduler import Task
    return Task(key, key, "GRADUATION", None, importance, start or date(2027, 2, 15), end, hours * 60)


def test_deadline_first_even_pace_worked_example():
    """20 h a week; A needs 50 h by the end of week 4, B 100 h by the end of week 9. Weeks 1-4: A at its even pace
    (12.5 h), B the rest (7.5 h); weeks 5-9: B 14 h, 6 h spare (left free)."""
    from datetime import date, timedelta
    from recommendation_system.src.weekly_scheduler import allocate
    d0 = date(2027, 2, 15)
    a, b = _task("A", 50, d0 + timedelta(days=28)), _task("B", 100, d0 + timedelta(days=63))
    seen = []
    for w in range(9):
        got, notes = allocate([a, b], d0 + timedelta(days=7 * w), 1200, 1200)
        assert not notes
        for t in (a, b):
            t.minutes -= got.get(t.key, 0)
        seen.append((got.get("A", 0), got.get("B", 0)))
    assert seen[:4] == [(750, 450)] * 4
    assert all(x == 0 and 830 <= y <= 850 for x, y in seen[4:])
    assert a.minutes_left == 0 and b.minutes_left <= 0


def test_a_clash_keeps_the_most_important_minimum_and_says_so():
    from datetime import date, timedelta
    from recommendation_system.src.weekly_scheduler import allocate
    d0 = date(2027, 2, 15)
    goal = _task("goal", 30, d0 + timedelta(days=7), importance=0.8)
    course = _task("course", 30, d0 + timedelta(days=7), importance=1.0)
    got, notes = allocate([goal, course], d0, 40 * 60, 40 * 60)
    assert got["course"] == 30 * 60 and got["goal"] == 10 * 60
    assert len(notes) == 1 and notes[0].startswith("DEADLINE_CLASH: goal needs 20 h more")


def test_spare_time_goes_to_undated_goals_by_importance():
    from datetime import date, timedelta
    from recommendation_system.src.weekly_scheduler import allocate
    d0 = date(2027, 2, 15)
    dated = _task("course", 10, d0 + timedelta(days=70))
    big, small = _task("big", 100, None, importance=0.6), _task("small", 100, None, importance=0.2)
    got, _ = allocate([dated, big, small], d0, 600, 600)
    assert got["course"] == 60  # its even pace, not more
    assert got["big"] > got["small"] > 0 and sum(got.values()) == 600
