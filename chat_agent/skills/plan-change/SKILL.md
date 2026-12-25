---
name: plan-change
description: >
  Change what the study plan is built from, or add a goal: learn or get good at some skills by a date or in a few
  weeks ("SQL and stats in 2 weeks", "prepare for X"), lock a course into a semester, switch the main goal, change study
  hours, study times, formats, subjects to avoid, drop or restore a recommended item, mark items done, record
  official results (grades, backlogs, CPI), change how strict a soft rule is, record an official waiver, or go back
  to an older plan version, add a short-term goal (a few skills by a date), or switch exam prep on or off. Load when the student asks to change any of these. Every change is shown as a card,
  runs only on the student's yes, and rebuilds the plan.
tools:
  - recommendation.set_pins
  - recommendation.confirm_courses
  - recommendation.add_short_goal
  - recommendation.switch_goal
  - recommendation.update_preferences
  - recommendation.update_record
  - recommendation.set_rule_settings
  - recommendation.record_rule_waiver
  - recommendation.revert_plan
  - recommendation.replan
  - recommendation.get_plan
  - recommendation.list_plans
  - recommendation.get_record
  - recommendation.catalogue
  - recommendation.check_plan_rules
---
# plan-change: change the plan's inputs

## Purpose
The plan is computed; the student changes its **inputs** (locks, goal, preferences, record, rule settings) and the
engine rebuilds the plan. Every tool here is a WRITE: calling it does not change anything. The server checks the
arguments, previews the change where the engine can, and shows the student a card. The tool result you get back is
`{proposed: true, card_id, title, summary_lines}`. Tell the student in one or two sentences what the card will do.
When they tap yes, code applies it and tells them the real result; you do not.

## Fields you send

### `set_pins(pins)`: course locks
`pins = [{code, term}]`, `term` like `2027-ODD` / `2027-EVEN`. **It replaces the whole list.** The engines offer
no way to read the current locks, so the state card shows "course locks set in chat" (the last list applied
through a card). Send that list plus the change. To unlock a course, send the list without it.
Result after yes: `unplaced_pins[{code, term, reason}]`, reasons: INFEASIBLE_WITH_PINS (cannot fit with the other
locks), CURRENT_TERM_REGISTRATION_CLOSED, NOT_PLACEABLE_IN_TERM (not offered then), COMPLETED, OUTSIDE_PLAN_HORIZON.

### `switch_goal(new_profile_ref, new_goal_id, target_date)`: main goal
- `new_profile_ref`: a goal id from `catalogue(what=goals)`, e.g. `g_gate_che`. Never invent one.
- `new_goal_id`: a new id for this goal instance; use `g_<profile_ref>_<yyyymmdd>`.
- `target_date`: `YYYY-MM-DD`, **required**: every goal has a deadline. Ask when they want to reach the goal; if they
  are unsure, suggest a date and let them confirm it (never choose one silently). Every topic studied for that goal is
  due by it.
It replaces the **primary** goal only and writes nothing else: the plan and the week stay as they were until the student
asks to plan (then `replan(event=plan.requested)`: the semester plan only; the week is the next step). Errors:
`GOAL_SWITCH_REJECTED` (the KB refuses it: say why from the message).

### `update_preferences(patch?, reject_items?, unreject_items?, completed_items?, replan?)`
`patch` keys (anything else is refused):
| Key | Value |
|---|---|
| `hours_per_week` | number |
| `study_windows` | list of `{days: [0-6], start: "HH:MM", end: "HH:MM"}`; 0 = Monday. **Replaces the whole list**: "weekdays 18:00-21:00 and Sunday 07:00-10:00" is two windows |
| `format_weights` | `{VIDEO: w, READING: w, CODE: w, PROBLEM_SET: w, QUIZ: w, MOCK_TEST: w}`, 0-1 |
| `max_item_minutes` | number: longest single study item |
| `timezone` | `+05:30` |
| `goal_hours` | `{<goal profile id>: hours per week}` |
| `excluded_subjects` | subject names (e.g. `mathematics`); required courses stay planned |
| `excluded_skills` | skill ids |
| `excluded_depts` | department codes |
`reject_items` / `unreject_items`: item ids (`ref_id` of a weekly item) to stop / restart recommending.
`completed_items`: item ids done outside the plan.
Undo is offered only after the agent has set preferences once before (it cannot read the current values).

### `update_record(completed?, backlogs?, clear_backlogs?, current_courses?, cpi?, close_term?)`
Official results only (from the institute, not "I think I passed").
- `completed = [{code, grade, term}]`.
- `backlogs = [{code, failed_term}]`.
- `clear_backlogs = [code]`.
- `current_courses = [code]`.
- `cpi`: 0-10.

Results for courses registered **this** term are accepted only with `close_term: true`, which also moves the
student to the next term. The server previews it with `dry_run`; if the preview fails, you get the error instead
of a card.

### `set_rule_settings(rules)` and `record_rule_waiver(waiver)`
- `rules = {rule_id: {weight: 0-100, treat_as_hard: bool}}` for **soft** rules only; `null` removes a setting. Hard
  rules are refused.
- `waiver = {rule_id, reference, granted_by, date, course?, term?}`: a waiver the institute (SUGC) **already
  granted**. Ask for the reference.

Load academic-rules for the rule ids.

### `revert_plan(to_version)` and `replan(event, dry_run?)`
- `revert_plan`: makes an older version current again, as a new version; refused if it no longer passes the rules.
- `replan`: `plan.requested` builds the semester plan only, `schedule.requested` builds the week from it; also rebuild after `calendar.changed`, `preferences.changed`, `evidence.recorded` or `profile.changed`.
  Rarely needed: every write above already replans, and calendar changes replan automatically.
- A full rebuild (every stage, every term): `profile.changed`. A student with **no plan yet** (get_plan says
  NOT_FOUND, e.g. right after onboarding) gets one with `replan(event="initial")`; `goal.changed` rebuilds after a goal
  change. Each is a card the student confirms. Propose the rebuild once; do not dry-run and then rebuild again in
  the same turn.

## Playbooks
1. **"Lock CS330 into next semester"**
   1. Load academic-rules.
   2. `check_plan_rules(edits=[{op: add, code: CS330, term: <next term>}])`.
   3. If a hard rule fails, say which one (witness message), and do not propose; offer a term that passes or the
      prerequisite.
   4. If it passes, `set_pins(pins = <current locks> + {CS330, term})`.
2. **"Switch my goal to data science"**
   1. `catalogue(what=goals)`.
   2. Find matching ids. If several, ask which, with their names as choices.
   3. `switch_goal` (the goal only; do not replan in the same turn).
      When you put up the card, say only that it changes their main goal. Do not say the plan or the week will be
      rebuilt: nothing else changes, and talk of a rebuild they never asked for confuses them.
   4. Say the goal is set and the plan still shows the old goal; offer once, lightly, to plan their courses around it.
      Only when they say yes: `replan(event=plan.requested)`, then tell them the courses it chose. Offer
      `replan(event=schedule.requested)` (builds the week from that plan) once, and run it only when they say yes.
3. **"I can only study 10 hours a week, evenings"**
   `update_preferences(patch={hours_per_week: 10, study_windows: [{days: [0,1,2,3,4], start: "18:00", end:
   "21:00"}]})`. If they gave no times, change only hours.
4. **"Don't show me that video again"**
   `get_plan(part=weekly)` → find its `ref_id` → `update_preferences(reject_items=[ref_id])`.
5. **"I got an A in CHE311 last sem"**
   Official? Then `update_record(completed=[{code: CHE311, grade: A, term: <term>}])`. If it is this term's
   course, it needs `close_term`; ask first.
6. **"Go back to my old plan"**
   `list_plans()` → confirm which version → `revert_plan(to_version)`.

## What the engine cannot do
Say so, then offer the closest valid option:
- No preview of a goal switch; no secondary goals (only the primary goal can be set); no pausing a goal.
- No per-semester credit cap; no "these two courses not in the same semester" rule. Offer: lock the courses into
  different semesters with `set_pins`.
- Study hours per weekday: not available. Offer `study_windows` (which days and times) or `hours_per_week`.
- "Only N hours this week" / "lighter this week": do **not** change `hours_per_week` (that is permanent). Load
  `calendar-change` and create the all-day lighter-week event it describes (factor = N / usual hours).
- Cannot read current locks or preferences set outside this chat.

## Never
- Never say a change is done before the student taps yes; the card result tells them.
- Never send `student_id` or `now`: the server adds them.
- Never record a grade the student is unsure of as official.
- Never propose two changes to the same thing at once (you get `TARGET_BUSY`): wait for the first card.

## Confirm courses for a later term (`recommendation.confirm_courses`, WRITE)
`courses: [{code, term}]`, each term after the current one (e.g. `2027-ODD`). Use it when the student says they
have taken up (registered for, chosen) a course for next semester. Every skill the course teaches joins their
skill set dated to that term, including skills no goal asked for, and the plan is rebuilt. Confirming the same term
again changes nothing; a new term replaces it. This term's registrations are `update_record`'s `current_courses`,
not this. Errors: `UNKNOWN_ID` (a code not in the catalogue: check `catalogue(courses)`), `INVALID_REQUEST` (a term
that is not after the current one).

## Short-term goals and exam prep (`recommendation.add_short_goal`, WRITE)
**`add_short_goal(goal_id, skills | course_code, target_date)`**: a short-term goal is a bucket of skills with a
deadline. `skills = [{skill_id, target_level}]` (skill ids from `catalogue`; never invent one), or `course_code` for all
of a course's skills; `target_date` `YYYY-MM-DD`, not in the past, and **required**: work it out from the Now date when
the student gave a period ("in 2 weeks"); ask only when they gave none. Pick the skills from `catalogue(what=skills)`
yourself; do not ask for ids. When they also give weekly hours, send `update_preferences` with them in the same
response. `goal_id`: a new id, `short_<skill>_<yyyymmdd>`; the same id again updates that goal. Its topics join the
weekly plan at their prep hours until the goal is closed (the current courses' topics too: that is the point of prep); a
topic mastered from questions leaves the plan, one still unmastered when the goal closes goes back to its full study
hours. It is not a main goal (`switch_goal`) and does not replace one. Errors: `UNKNOWN_ID` (a skill or course not in
the catalogue), `INVALID_REQUEST` (no skills, a bad or past date, or a `goal_id` that is a main goal).

**Asking which kind of goal they mean.** When it is unclear, ask in the student's terms, never with tool names:
"Do you want this as your main goal, the direction your whole plan works towards, or as a short-term goal you focus on
for the next few weeks alongside it?" Then say what happens next in plain words ("then I'll lay out your week").

**Exam prep is a short-term goal, with one path.** There is no separate exam-prep switch. Putting an exam on the
calendar (`calendar.add_exam` for a competitive exam, `user_edit` CREATE of an exam event for a course exam: see
calendar-change) makes the short-term goal `exam_<event_id>` by itself: its skills are the event's skill links, else its
course's skills, else the skills of the student's goals that share the exam's tags; its deadline is the exam's date. You
do not add it twice. Call `add_short_goal` for exam prep only to narrow the bucket to the skills the exam covers (use the
same `exam_<event_id>` goal id), or when the student wants preparation for something with no calendar event.

**Learning rate.** Every student has a speed multiplier, 1 to start, learnt from the topics they complete (hours
studied against the topic's hours). It shortens or lengthens the hours of every topic and of exam preparation; the
student cannot set it and you never edit it. If asked why the hours are what they are, say the plan follows their pace.
