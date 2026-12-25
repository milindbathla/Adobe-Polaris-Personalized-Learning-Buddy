"""A topic whose course is not in the engine KB is a pending reference (CLAUDE.md 9.1), not an integrity failure.

Found by the S1 simulation: on the Supabase database kb.course is empty while kb.topic still names its courses, and
GraphIntegrityError made the recommender unusable."""
from recommendation_system.src.graph import JSONGraphLoader
from recommendation_system.src.models import Topic


def test_topic_with_missing_course_is_a_warning(store):
    kb = store.load_kb()
    kb.competency.topics.append(Topic(id="t_ghost", course_code="ZZZ999", title="Ghost topic", teaches=[], study_hours=4, prep_hours=1.6))
    g = JSONGraphLoader().load(kb)          # strict mode: must not raise
    assert g.problems == []
    assert any("ZZZ999" in w for w in g.pending_references)
    assert "ZZZ999" not in g.courses_teaching("sk_dsa")
