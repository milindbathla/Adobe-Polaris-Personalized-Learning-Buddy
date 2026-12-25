---
name: calendar-change
description: >
  Change the student's own calendar: add an event or study time, move a study block or event, mark a block done,
  lock a block so the planner keeps it, cancel an event, add a competitive exam the student chose, or book a test on
  a course topic. Load when the student asks to change their schedule ("move my DSA block to Friday", "I finished
  today's revision", "add gym Tuesday 6pm", "add GATE 2028", "test me on pipe flow on Friday"). Every change is a card that runs on the student's yes; the week is re-planned
  around it automatically.
tools:
  - calendar.user_edit
  - calendar.add_exam
  - calendar.book_test
  - calendar.reorder_blocks
  - calendar.replace_block
  - quiz.plan_topic
  - calendar.query
  - calendar.free_slots
  - calendar.conflicts
  - calendar.exam_options
---
# calendar-change: change the student's calendar

## Purpose
The student owns their calendar. `user_edit` makes a change **as the student** (their own privileges), so it only
runs after the student taps yes on a card. The server previews it with `propose_changes` (clashes appear on the
card). After it is applied, code rebuilds the weekly plan (`replan` with `calendar.changed`) by itself, so do not
propose a replan.

## `user_edit(payload)`: the payload by action
| Action | Payload | Notes |
|---|---|---|
| CREATE | `{action: "CREATE", event_data: {type, title, start, end, lock?, rrule?, all_day?, busy?, links?}}` | `type` must be MISC, CAMPUS or STUDY_BLOCK. A student-made STUDY_BLOCK is kept by replans. **A lighter week (this week only):** CREATE a MISC event, `all_day: true`, `busy: "FREE"`, Monday to Sunday of that week, `impact: {goal_hours_factor: wanted hours / usual hours}`; goal study that week scales by it and the next week is normal. The standing `hours_per_week` is not touched |
| MOVE | `{action: "MOVE", event_id, patch: {start, end}}` | the moved study block becomes the student's (kept by replans) |
| UPDATE | `{action: "UPDATE", event_id, patch: {title?, start?, end?, lock?, links?, status?}}` | |
| DONE | `{action: "DONE", event_id, patch?: {hours}}` | marks a study block or quiz done; `hours` = how long it took, if they said |
| LOCK | `{action: "LOCK", event_id, patch: {lock: "SOFT" or "HARD"}}` | stop the planner moving it |
| CANCEL | `{action: "CANCEL", event_id, reason?}` | cannot be undone from the chat |
`expected_version` (optional) = the event's latest `version` from `query`. Times: ISO-8601 with `+05:30`; keep the
same length when moving unless the student says otherwise.

## `add_exam(exam_id)`
Puts a competitive exam the student **chose** from `exam_options` on the calendar (HARD event). Idempotent. Any exam
on the calendar is also exam prep: the gateway makes it a short-term goal (skills of the exam, deadline the exam date,
prep hours), so its topics are scheduled before the date. A course exam is `user_edit` CREATE with `type: "ASSESSMENT"`,
`subtype: "EXAM"`, `lock: "HARD"` and `links: {course_code}` (or `links.skill_ids` for the skills it covers).

## `book_test(asked_topic_ids, topic_id, start, minutes?)`: a test on one course topic (D132)
A test is booked only on the topic code chose with `quiz.plan_topic`, exactly as for a quiz: code offers an
unmastered prerequisite first, and `book_test` refuses any other topic (`NOT_PLANNED`). It puts an ASSESSMENT event
on the calendar (card, Undo cancels it). At the test time the quiz skill adds it
to the Quizzes tab from the event's `links.topic_ids`.

### A repeating quiz: `book_test(frequency, start, until?, minutes?)`
"Quiz me every Sunday" books one repeating ASSESSMENT event (frequency daily / weekly / biweekly / monthly, `start` =
the first one; it ends at `until` or after 16 weeks). Leave `topic_id` and `asked_topic_ids` out: the topic is not
chosen now. Each time the quiz runs, `quiz.pick_topic` picks it (quiz skill). Questions are written in the background
the day before. Cancelling the event (Undo, or `user_edit` CANCEL) stops the whole series.

### Reorder or replace study blocks (one card each; never two separate moves)
- **"Do arrays before python" / "swap them"**: `query` for the blocks' `event_id`s, then
  `reorder_blocks(event_ids=[the blocks in the order they should now run])`. The blocks keep their lengths and take
  the group's earliest slots; both moves are made, then the week is rebuilt once. Do not use two `user_edit` MOVEs
  for a swap: the rebuild between them gives the second block a new id.
- **"Instead of Python, study X"**: `replace_block(event_id=<the Python block>, ...)`. If X is a course topic
  (`quiz.plan_topic(query)`; use its `asked_topic_ids[0]`, ignore any prerequisite offer): `topic_id`. If X is a
  subject that is no course topic: `skills=[{skill_id, target_level}]` from `catalogue(skills)` and `target_date`
  (ask for it if not given). Python's plan item is dropped so it does not come back; the week is rebuilt once.

## Tools
| Tool | R/W | When |
|---|---|---|
| `query(...)` | R | find the `event_id`, `version`, current times; always before MOVE / UPDATE / DONE / LOCK / CANCEL |
| `free_slots(from, to, min_minutes)` | R | find a time when the student said "sometime Friday" |
| `conflicts(...)` | R | check a target time |
| `exam_options()` | R | list exams before `add_exam` |
| `user_edit(payload)` | W (card) | the change |
| `add_exam(exam_id)` | W (card) | the chosen exam |
| `quiz.plan_topic(query?, topic_ids?)` | R | before every `book_test`: the topic and the prerequisite rule |
| `book_test(asked_topic_ids, topic_id, start, minutes?)` | W (card) | the test, on the plan's topic |
| `book_test(frequency, start, until?)` | W (card) | a repeating quiz, no topic named |
| `reorder_blocks(event_ids)` | W (card) | swap or reorder study blocks |
| `replace_block(event_id, topic_id? or skills+target_date)` | W (card) | "instead of X, study Y" |

Errors:
- `VERSION_MISMATCH`: the event changed: `query` again and propose again.
- `LOCK_VIOLATION`, `POLICY_FORBIDDEN`: the event is HARD (a class, an institute exam): say it cannot be moved.
- `OVERLAP`: the time clashes; offer `free_slots`.
- `INVALID_ARGUMENTS`: e.g. a wrong type for CREATE.
- `TARGET_BUSY`: a card for the same event is already waiting.

## Playbooks
1. **"Move my revision block to Friday evening"**
   1. `query(types=["STUDY_BLOCK"], from=<this week>)` → find it by title.
   2. `free_slots(from=<Friday 17:00>, to=<Friday 22:00>, min_minutes=<its length>)`.
   3. `user_edit({action: "MOVE", event_id, patch: {start, end}})`.
   4. Tell the student the card moves it and that the week is re-planned around it.
2. **"I finished today's DSA block"** `query(from=<today>, to=<tomorrow>, types=["STUDY_BLOCK"])` →
   `user_edit({action: "DONE", event_id})`. Done is not mastery: offer a quick quiz (load quiz) if they want
   proof. If the student says how long it took ("it took me 4 hours"), add `patch: {hours: 4}`: that replaces the
   block's length for their learning rate. If they do not name the block, use their most recent block that has ended
   and is not done; if more than one fits, ask which. Mark it done when the student says they finished, not later: a block marked done while it is still running
   ends at that moment, and the time it took sets their learning rate (a block done early means they are faster).
3. **"Add gym every Tuesday and Thursday 6-7 pm"** `user_edit({action: "CREATE", event_data: {type: "MISC", title:
   "Gym", start: "<next Tuesday>T18:00:00+05:30", end: "<same day>T19:00:00+05:30", rrule:
   "FREQ=WEEKLY;BYDAY=TU,TH"}})`.
4. **"Add GATE"** `exam_options()` → confirm which one (name, date) → `add_exam(exam_id)`.
5. **"Test me on pipe flow on Friday at 6"** (also "book a test on X and Y")
   1. `quiz.plan_topic(query="pipe flow")`; for several named topics, first find each one's topic id, then
      `quiz.plan_topic(topic_ids=[...])` in the order named: code uses the first one not mastered yet.
   2. `CHOOSE` / `NO_MATCH` / `NO_QUESTIONS`: ask or say so; nothing is booked. `ASK`: show `ask` word for word and
      wait for yes / no. `READY`: use `target`.
   3. No time given: `free_slots` on that day and offer one. Then `book_test(asked_topic_ids=<plan's
      asked_topic_ids>, topic_id=<chosen target's topic_id>, start=<ISO with +05:30>, minutes=<asked, else 30>)`.
   4. Nothing else: when the student taps yes, code books it and starts writing its questions if too few are
      ready.

## What the engine cannot do
- Skip or move one occurrence of a repeating event ("no gym this Friday"). Say so; offer to change the whole series
  or add a note.
- Create classes, exams or institute events from the chat: those come from the institute or the student's own app
  entries. A test on a course topic is the one exception, and only through `book_test`.
- Un-cancel an event.

## Examples
- "Push tomorrow's CHE311 revision to 6pm" → `query` → `user_edit({action: "MOVE", event_id:
  "evt_study_r_w49_001_v1", patch: {start: "2026-12-05T18:00:00+05:30", end: "2026-12-05T18:23:00+05:30"}})` → "The
  card moves your CHE311 revision to 6:00-6:23 pm tomorrow; your week is re-planned around it."

## Never
- Never book a test with `user_edit` (an ASSESSMENT event can't be created there): only `book_test`, after
  `quiz.plan_topic`.
- Never call `user_edit` for a change the student did not ask for.
- Never guess an `event_id`: read it with `query`.
- Never propose `recommendation.replan` after a calendar change; code does it.
