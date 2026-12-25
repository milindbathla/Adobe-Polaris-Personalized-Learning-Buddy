"""Concept crosswalk (D92, layer 1): kb.concept_link, built by make reset, ties entities that share no id."""
from __future__ import annotations

from backend.app.ingest.concept_links import Links, _content, _phrase


def _links(kb_reader, src: str, dst_type: str) -> dict[str, str]:
    rows, _ = kb_reader.rows("SELECT dst_ref, method FROM kb.concept_link WHERE src_ref = %s AND dst_type = %s",
                             (src, dst_type))
    return {r["dst_ref"]: r["method"] for r in rows}


def test_explicit_links_cover_the_course_skill_map_and_topic_owners(kb_reader):
    assert _links(kb_reader, "skill:sk_dsa", "course").get("course:CS201") == "explicit"
    assert _links(kb_reader, "topic:t_conduction", "course").get("course:CHE212") == "explicit"
    assert _links(kb_reader, "course:CHE212", "topic").get("topic:t_conduction") == "explicit"  # both directions


def test_name_links_join_skill_vocabularies_and_tracks(kb_reader):
    # "Data Structures & Algorithms" (engine) inside "Data structures and algorithms fundamentals" (placement)
    assert _links(kb_reader, "skill:sk_dsa", "skill").get("skill:dsa_core") == "name"
    assert "skill:dsa_core" in _links(kb_reader, "track:SWE-02", "skill")


def test_a_pair_keeps_its_strongest_method():
    L = Links({"a": "skill", "b": "course"})
    L.add("a", "b", "vector", 0.7)
    L.add("a", "b", "explicit", 1.0)
    L.add("a", "b", "name", 0.8)
    assert {(s, d, m) for s, d, _, _, m, _ in L.rows()} == {("a", "b", "explicit"), ("b", "a", "explicit")}


def test_names_match_on_content_words():
    assert _content("Data Structures & Algorithms") == _content("data structures and algorithms")
    assert _phrase("Introduction to", 5) is None
