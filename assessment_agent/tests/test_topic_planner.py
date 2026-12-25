"""Topic choice for quiz slots: only topics the question bank covers, repeated when there are fewer than slots."""
from __future__ import annotations

from assessment_agent.topic_planner import TopicPlanner


class _Chunk:
    topics = ["Heat conduction", "Convection", "Radiation", "Mass diffusion", "Fouling"]


class _KB:
    def by_course(self, course):
        return _Chunk()


def test_slots_use_covered_topics_only_and_repeat_them():
    covered = {"Heat conduction", "Convection"}
    pl = TopicPlanner(_KB())
    got = [pl.pick("CHE201", covered=covered.__contains__) for _ in range(5)]
    assert set(got) == covered and len(got) == 5


def test_nothing_covered_keeps_the_whole_list_so_the_job_reports_it():
    got = {TopicPlanner(_KB()).pick("CHE201", covered=lambda t: False)}
    assert got <= set(_Chunk.topics)
