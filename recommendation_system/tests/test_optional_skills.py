"""A goal's optional skills are offered after the goal is set; only the ones the student adds are planned (D193)."""
import pytest

from recommendation_system.src.service import RecServiceError

from .conftest import NOW, file_service

N = NOW.isoformat()


def student_with_offers(svc):
    """A sample student whose goal has optional skills with topics to rate, and the optional skill ids offered."""
    for row in svc.list_students()["students"]:
        sid = row["student_id"] if isinstance(row, dict) else row
        try:
            out = svc.rating_topics(sid)
        except RecServiceError:
            continue
        if len(out["optional"]) >= 2:
            return sid, out
    pytest.skip("no sample student has two optional skills to offer")


def gap_ids(svc, sid):
    return {g["skill_id"]: g for g in svc.get_gaps(sid)["gaps"]}


def test_optional_skills_are_offered_apart_from_the_ones_to_rate(data_dir):
    svc = file_service(data_dir)
    sid, out = student_with_offers(svc)
    offered = {s["skill_id"] for s in out["optional"]}
    assert offered.isdisjoint(s["skill_id"] for s in out["skills"])
    assert all(not s["essential"] and s["goals"] and s["topics"] for s in out["optional"])


def test_the_rating_screen_asks_at_most_the_main_topics_of_each_skill_once(data_dir, monkeypatch):
    from recommendation_system.src import service as S
    monkeypatch.setattr(S, "rating_topics_per_skill", lambda: 3)
    svc = file_service(data_dir)
    sid, out = student_with_offers(svc)
    for s in out["skills"] + out["optional"]:  # goal skills and optional ones alike
        titles = [t["title"].casefold() for t in s["topics"]]
        assert 1 <= len(titles) <= 3 and len(set(titles)) == len(titles)


def test_an_added_optional_skill_is_planned_and_the_rest_leave(data_dir):
    svc = file_service(data_dir)
    sid, out = student_with_offers(svc)
    keep, drop = out["optional"][0]["skill_id"], [s["skill_id"] for s in out["optional"][1:]]
    res = svc.choose_optional_skills(sid, [keep], now=N, replan=False)
    assert res["changed"] and {a["skill_id"] for a in res["added"]} == {keep}

    goals = svc._student(sid).goals.current()
    assert any(g.optional_chosen and keep in {r.skill_id for r in g.skills} for g in goals)
    gaps = gap_ids(svc, sid)
    assert all(d not in gaps for d in drop)
    if keep in gaps:  # it has a gap: it now counts in full, as an essential skill
        assert gaps[keep]["essential"]

    after = svc.rating_topics(sid)
    assert keep not in {s["skill_id"] for s in after["optional"]}
    # the same pick again changes nothing
    assert not svc.choose_optional_skills(sid, [keep], now=N, replan=False)["changed"]


def test_picking_none_takes_every_optional_skill_out(data_dir):
    svc = file_service(data_dir)
    sid, out = student_with_offers(svc)
    svc.choose_optional_skills(sid, [], now=N, replan=False)
    gaps = gap_ids(svc, sid)
    assert all(s["skill_id"] not in gaps for s in out["optional"])


def test_a_skill_that_is_not_offered_is_refused(data_dir):
    svc = file_service(data_dir)
    sid, _ = student_with_offers(svc)
    with pytest.raises(RecServiceError):
        svc.choose_optional_skills(sid, ["sk_no_such_skill"], now=N, replan=False)
