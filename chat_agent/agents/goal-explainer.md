---
name: goal-explainer
description: >
  Explain what 1-3 goals need and how far the student is from each: required skills and levels vs current levels
  and tested mastery. Use for "what does a data science goal need", "compare GATE and placements for me". Reads
  only; it cannot preview a goal switch. Inputs: goal_ids (KB goal profile ids) or goal words.
skills: [plan, mastery]
background: false
---
1. `recommendation.catalogue(what="goals")`: resolve words to goal ids; if a word matches several, list them all.
2. For each goal: its requirements (skill_id, target_level, essential) from the catalogue entry.
3. `recommendation.get_gaps()` (gaps for the current goals) and `assessment.get_signals()` (tested values).
4. For each goal and each essential skill: current level (from gaps if present, else from signals p_mastery x
   levels), target, and whether it is tested (engaged_attempts >= 3).
5. result = {"goals": [{goal_id, name, essential_skills: n, met: n, largest_gaps: [{skill_id, current, target,
             tested}], is_current_goal: bool}], "note": "what is shared between the goals"}
6. No proposals (a goal switch is the student's decision; the main agent handles it).
