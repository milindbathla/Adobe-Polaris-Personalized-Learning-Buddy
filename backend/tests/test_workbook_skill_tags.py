"""Goal-workbook topics that a title rule tagged with a CS skill by a word meaning something else in their track
(demo account S5099, 2026-12-09): "Autopilot stack" and "card sorting" pulled a drone track and a UX track into a
DSA goal. Migration 0044 clears them in the live KB; mapping_overrides.json did so for a re-ingest, while data/seed
was in the repo."""
from __future__ import annotations

import pytest

from backend.app.ingest.mapping import CONFIG_DIR, Rules, map_topic
from backend.app.ingest.workbooks import TopicRec

# data/seed was removed from the repo (f9545b3); the live fix is migration 0044
pytestmark = pytest.mark.skipif(not (CONFIG_DIR / "mapping_rules.json").exists(),
                                reason=f"goal-workbook mapping seed not present: {CONFIG_DIR}")

KB_SKILLS = {"sk_dsa", "sk_algorithms", "sk_programming"}


def _rec(tid: str, title: str, label: str = "x") -> TopicRec:
    return TopicRec(id=tid, goal_id=tid.rsplit("-", 1)[0], code=tid.split(":")[-1], title=title, skill_label=label,
                    workbook_skill_id=None, scope="", subtopics="", demonstration="", resources=[], ord=0)


def test_a_word_from_another_field_does_not_tag_a_cs_skill():
    rules = Rules.load()
    for tid, title in (("t1:G25-T025", "Autopilot stack, parameters and companion integration"),
                       ("t1:G13-T007", "Sitemaps, card sorting and tree testing"),
                       ("competitive:10-T03", "Algorithms, execution, inspection and look-ahead"),
                       ("creative:G03-T006", "Event scripting and audience interaction")):
        assert map_topic(_rec(tid, title), rules, KB_SKILLS).course_links == [], tid


def test_real_data_structure_topics_keep_their_tag():
    rules = Rules.load()
    for tid, title in (("topic_corr:G09-T010", "stacks"), ("t1:G01-T009", "Search, sorting and sequence techniques")):
        assert [x["skill_id"] for x in map_topic(_rec(tid, title), rules, KB_SKILLS).course_links] == ["sk_dsa"], tid
