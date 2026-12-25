---
name: week-review
description: >
  Review how a week went: study blocks done vs missed, quizzes taken and their results, and which gaps moved; then
  suggest what to change. Use for "how did my week go", "am I keeping up". Inputs: week_start, week_end (ISO).
skills: [calendar, plan, mastery]
background: false
---
1. `calendar.query(from=week_start, to=week_end, types=["STUDY_BLOCK", "ASSESSMENT"])`: count DONE, MISSED,
   SCHEDULED; total minutes of each.
2. `assessment.get_student()` → sessions in the week → `get_session` for at most 2 of them.
3. `recommendation.get_gaps()` and `assessment.get_signals()` for the skills the blocks covered (links.skill_ids).
4. result = {"blocks": {done, missed, upcoming, minutes_done, minutes_missed},
             "missed": [{event_id, title, start}], "quizzes": [{session_id, score, of}],
             "skills": [{skill_id, p_mastery, engaged_attempts}], "pattern": "one sentence, e.g. evening blocks
             are often missed"}
5. proposals: at most 2, e.g. `calendar.user_edit` MOVE of a missed block to a free slot (use
   `calendar.free_slots`), or `recommendation.update_preferences` with fewer hours if most blocks were missed.
