"""Engine-side topic choice for blueprint slots (doc step 1: the LLM never picks the topic)."""
from __future__ import annotations

import threading
from collections import Counter
from typing import Callable, Iterable

from .knowledge_base import KnowledgeBase


# Syllabus fragments that are headings, not testable topics.
TOPIC_STOPWORDS = {"introduction", "applications", "overview", "special topics", "basic concepts",
                   "modern chemical processes"}


class TopicPlanner:
    """Engine-side topic choice (doc step 1: the LLM never picks the topic).

    Rotates through a course's syllabus topics, least-used first (ties in syllabus order), counted across
    every assessment in the run, so the student does not see the same topic again while unused ones remain.
    """

    def __init__(self, kb: KnowledgeBase, already_used: Iterable[tuple[str, str]] = ()):
        self.kb = kb
        self.used: Counter = Counter(already_used)  # (course, topic) pairs the student has already had
        self._lock = threading.Lock()

    def topics(self, course: str) -> list[str]:
        c = self.kb.by_course(course)
        if c is None:
            return []
        return [t for t in c.topics if len(t) >= 5 and t.lower() not in TOPIC_STOPWORDS]

    def pick(self, course: str, exclude: set[str] = frozenset(), allowed: tuple[str, ...] = (),
             covered: Callable[[str], bool] | None = None) -> str:
        """``covered``: whether the question bank can write on a topic. A slot on an uncovered topic fails
        ("no_bank") before anything is written, so the quiz came out short; covered topics are used (repeated when
        there are fewer than slots). When none is covered the whole list stays, and the job says so."""
        with self._lock:
            base = [t for t in self.topics(course) if not allowed or t in allowed] or self.topics(course)
            if covered is not None:
                base = [t for t in base if covered(t)] or base
            pool = [t for t in base if t not in exclude] or base
            if not pool:
                return ""
            t = min(pool, key=lambda x: (self.used[(course, x)], self.topics(course).index(x)))
            self.used[(course, t)] += 1
            return t
