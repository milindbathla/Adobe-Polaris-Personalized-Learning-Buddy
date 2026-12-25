---
name: materials
description: >
  Swap the study material of a block for another on the same topic (a different video, article or practice set).
  Load when the student wants other material for something in their week ("a video instead of this article",
  "something shorter on graphs", "I don't like this one"). The change is a card that runs on the student's yes.
tools:
  - calendar.query
  - recommendation.list_materials
  - recommendation.swap_material
---
# materials: swap a block's study material

## Purpose
Each study block in the week is for one topic and shows one material for it (a video, an article or a practice
set), the best fit for the student's own format preference. The student can ask for another material for the same
topic. The block, its time and its topic do not change.

## Steps
1. Find the block: `calendar.query` for the week; its study event has `links.topic_ids`.
2. `list_materials(topic_id)`: `current` (what the block shows) and `alternatives` (title, format, minutes), best
   first. Offer the one or two that match what they asked for ("shorter", "a video"); never invent a material.
3. When they pick one: `swap_material(topic_id, to_ref_id)`. It is a card.

## Never
- Use a `to_ref_id` that did not come from `list_materials`; any other id is refused.
- Offer something else when there are no alternatives: say so.
