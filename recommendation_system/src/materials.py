"""Study material for a topic, ranked one way for everyone who asks: the scheduler when it picks a block's material,
the Timeline's "swap material" list and the chat's swap tool all call ``ranked``.

The student's format weights (VIDEO, READING, PROBLEM_SET, ... as asked at onboarding) rank materials; a material the
student picked themselves comes before any weight. A format with no weight counts 1 (no preference stated)."""
from __future__ import annotations

from typing import Any, Iterable

from .candidates import MEDIA_FORMATS
from .models import Preferences, Resource

# a resource's format -> the preference it stands for
PREFERENCE_OF = {"VIDEO": "VIDEO", "LECTURE": "VIDEO", "PODCAST": "VIDEO", "READING": "READING", "ARTICLE": "READING",
                 "CHAPTER": "READING", "PRACTICE": "PROBLEM_SET"}
PICKED = 100.0  # a picked material outranks any weight (weights are 0 to 1)


def weight(prefs: Preferences, ref_id: str, fmt: str) -> float:
    if ref_id in prefs.preferred_items:
        return PICKED
    return prefs.format_weights.get(PREFERENCE_OF.get(fmt, fmt), 1.0)


def ranked(graph: Any, prefs: Preferences, topic_ids: Iterable[str], exclude: Iterable[str] = ()) -> list[Resource]:
    """Materials covering any of the topics, best first (media and practice only, not whole courses)."""
    topics = set(topic_ids)
    skip = set(exclude) | set(prefs.rejected_items) | set(prefs.completed_items)
    cap = prefs.max_item_minutes
    found = {rid: r for t in topics for rid, _ in graph.resources_by_topic.get(t, [])
             for r in [graph.resources[rid]] if rid not in skip and (r.format in MEDIA_FORMATS or r.format == "PRACTICE")
             and (not cap or r.duration_min <= cap)}
    return sorted(found.values(), key=lambda r: (-weight(prefs, r.id, r.format), -r.quality, r.duration_min, r.id))
