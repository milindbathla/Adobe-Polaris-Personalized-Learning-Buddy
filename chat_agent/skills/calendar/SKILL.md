---
name: calendar
description: >
  Show the student's schedule: classes, exams, study blocks and other events for a day or week, free time, clashes,
  upcoming exams and deadlines, how heavy a week is, and competitive exams (GATE, GRE) that fit their goal. Load for
  "what's on today / this week", "when am I free", "when is my exam", "what did I miss", "is anything clashing",
  "which exams should I sit". Not for changing the calendar (load calendar-change).
tools:
  - calendar.query
  - calendar.free_slots
  - calendar.conflicts
  - calendar.deadline_horizon
  - calendar.load_curve
  - calendar.exam_options
  - calendar.history
---
# calendar: read the student's calendar

## Purpose
The calendar object holds every event of the student: institute events (exam weeks, holidays), classes, their own
events, the planner's study blocks, and booked quizzes. Times are ISO-8601 with `+05:30`. You only read here.

## Fields

### Event (`query` → `events[]`)
| Field | Meaning |
|---|---|
| `event_id` | id; needed for any change |
| `version` | goes up on every change; a change must send the latest |
| `type` | ACADEMIC (institute), COURSE (class), COMPETITIVE_EXAM, CAREER, CAMPUS, MISC (student's own), GOAL_CHECKPOINT, STUDY_BLOCK (planner or student study time), ASSESSMENT (a quiz) |
| `subtype` | e.g. REVISION, PLANNED_STUDY |
| `title`, `start`, `end`, `all_day` | |
| `rrule` | repeats, e.g. `FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20270430` |
| `busy` | BUSY blocks study time; FREE does not |
| `lock` | HARD: fixed (classes, exams; only the owner changes it). SOFT: change with a yes. FLEXIBLE: the planner may move it |
| `status` | SCHEDULED, DONE, MISSED, CANCELLED, RESCHEDULED |
| `source`, `created_by` | PLANNER, STUDENT, INSTITUTE... A study block with `created_by: STUDENT` is kept by later replans ("pinned") |
| `links` | `{course_code, skill_ids, topic_ids, goal_ids, ref_id, kind}`: what the block is for; `ref_id` is the plan item (load plan, `explain_item(ref_id)`) |
| `prep` | `{lead_days, est_hours}`: kept on the event; exam prep itself is a short-term goal made from the exam (D186) |
| `impact.goal_hours_factor` | 0-1: how much goal study that week can take (exam weeks are lower) |
| `plan_version` | the plan that wrote a study block |

### Other results
- `free_slots`: `[{start, end, minutes}]` inside the daily window (default 08:00-22:00), at least `min_minutes`.
- `conflicts`: `[{event_ids, kind OVERLAP|PREP_DEFICIT|LOCK_VIOLATION, description, suggestion}]`.
- `deadline_horizon`: HARD events in the next `horizon_days`, with their preparation windows.
- `load_curve(week_start, week_end)`: `goal_hours_factor` for that week.
- `exam_options`: exams that match the student's goal tags: `{exam_id, name, exam_date, registration_open,
  registration_close, prep_lead_days, added}`. `all=true` lists every exam.
- `history(include_history?)`: every version of every event.

## Tools
| Tool | R/W | When | Arguments |
|---|---|---|---|
| `query(from?, to?, types?, status?, course_code?, goal_id?)` | R | any "what's on" | ISO datetimes with +05:30; filter by type to keep it short |
| `free_slots(from, to, min_minutes?)` | R | "when am I free" | |
| `conflicts(from?, to?)` | R | "is anything clashing" | |
| `deadline_horizon(from, horizon_days?)` | R | "what's coming up" | default 14 days |
| `load_curve(week_start, week_end)` | R | "how heavy is that week" | |
| `exam_options(all?)` | R | "which exams should I sit", "when is GATE" | |
| `history(include_history?)` | R | "what happened to that block" | large: prefer `query` |

Errors: `INVALID_ARGUMENTS` (dates must be ISO-8601), `NOT_FOUND`.

## Playbooks
1. **"What's on this week?"** `query(from=<Monday 00:00>, to=<next Monday 00:00>)` → by day: classes and exams
   first, then study blocks with minutes, marking DONE / MISSED.
2. **"When am I free tomorrow evening?"** `free_slots(from=<tomorrow 17:00>, to=<tomorrow 22:00>,
   min_minutes=30)`.
3. **"What did I miss?"** `query(status="MISSED")` for the last 2 weeks; offer to move them (load calendar-change).
4. **"Which exams fit my goal?"** `exam_options()` → name, date, registration window, prep lead time. Adding one
   is a change (calendar-change, `add_exam`), only after the student picks it.

## What the engine cannot do
- A repeating event is one event: you cannot show or change a single occurrence separately.
- Study windows per weekday are set in the plan preferences (plan-change), not here.

## Examples
- "Anything tomorrow?" → `query(from="2026-12-05T00:00:00+05:30", to="2026-12-06T00:00:00+05:30")` → "Tomorrow:
  10:00-10:23 Revision: CHE311 part 1, and nothing else."

## Never
- Never invent an event, a time or an exam date.
- Never treat a MISSED or CANCELLED block as upcoming.
