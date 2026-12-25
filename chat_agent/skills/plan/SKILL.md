---
name: plan
description: >
  Read and explain the student's study plan: which courses in which semester, this week's and next week's study
  items, skill gaps, and the academic record (grades, credits done and left). Load when the student asks "what
  should I take next sem", "what's in my plan", "why is X in my plan", "what am I weak at", "how many credits do I
  have left", "what do I study this week". Not for changing the plan (load plan-change) or for rule questions with
  no plan change (load academic-rules).
tools:
  - recommendation.get_plan
  - recommendation.list_plans
  - recommendation.explain_item
  - recommendation.get_gaps
  - recommendation.get_record
  - recommendation.catalogue
  - recommendation.get_skill_progress
  - recommendation.hours_options
  - recommendation.elective_options
  - recommendation.replan
---
# plan: read the recommendation engine's plan

## Purpose
The recommendation engine builds one plan per student from their record, goals, mastery, preferences and calendar.
A plan has two parts: a **semester plan** (which course in which term, until graduation) and a **weekly plan** (study
items week by week up to the main goal's deadline; only the next 2 weeks, `calendar_weeks`, are written into the
calendar as study blocks, and the later weeks are an outline that moves as the plan changes). Every change makes a new plan
version; old versions are kept. You only read here.

**No plan yet, or a plan for an old goal.** When `get_plan` has no plan (or the state card says "goal set, no plan
yet" / "the plan was built for the previous goal") and the student asks for their courses or semester plan, that is
their yes: `replan(event=plan.requested)`, then read the courses out term by term. Do not offer to set the goal
again: it is set. Only when the student has no goal at all (`GOAL_NEEDED`) does a goal come first.

## Fields

### Plan (`get_plan` → `result.plan`)
| Field | Meaning |
|---|---|
| `plan_version` | version number; `result.current_plan_version` is the live one |
| `trigger` | why this version was made: INITIAL, GOAL_CHANGE, EVIDENCE, PROFILE_CHANGE, PREFERENCES_CHANGE, CALENDAR_CHANGE, PRIORITY_SWITCH, GOAL_PAUSE, GOAL_RESUME, REVERT |
| `active_goal_refs` | KB goal profile ids the plan serves (e.g. `g_gate_che`); names via `catalogue(what=goals)` |
| `scope` | `full` = every degree rule checked; `first` = built from onboarding data only, some whole-degree rules wait (`deferred_rules`) |
| `semester_plan.terms[]` | `{term, total_credits, courses[], open_courses[]}`; a term is written `2027-ODD` / `2027-EVEN` |
| `courses[]` | `{code, slot, stream, why, credits, reason_trace}` |
| `slot` | which requirement the course fills **for this student's programme**: DC (core), DE (department elective), OE (open elective), IC (institute core), HSS, ESO (engineering science), DC_ALT (one of several core options), SCHEME. The same course can be DC for one branch and OE for another |
| `stream` | what the item serves: GRADUATION (degree), BACKLOG (failed course), GOAL_PRIMARY, GOAL_SECONDARY, EXPLORE (no goal yet) |
| `why` | one-line reason written by the engine; quote it |
| `unmet_slot_credits` | credits per slot the plan could not fill |
| `unplaced_pins` | courses the student locked that the plan could not hold, with `reason` |
| `weekly_plan.week`, `horizon_weeks` | ISO weeks covered, e.g. `2026-W49` |
| `weekly_plan.items[]` | `{rec_id, kind, ref_id, title, stream, scheduled_time, minutes, format, skill_ids, topic_ids, pinned, event_id, reason_trace}` |
| `kind` | media (video/reading), practice, assessment, prep (exam preparation), revision, goal_resource, goal_practice, opportunity (hackathon etc.) |
| `budget_minutes` | minutes per stream this week, plus `free` (free time found), `buffer`, `pinned` (student-kept blocks), `prep` |
| `per_week[]` | per week: `free`, `scheduled_minutes`, `goal_hours_factor` (below 1 in exam weeks only when the student chose `focus_courses`) |
| `unscheduled[]` | items that did not fit |
| `reason_trace` | `{goal_id, gap_skill, rule_ids[]}`: the goal and the skill gap behind the item; `rule_ids` like `COURSE:CHE311`, `COURSE_REVISION`, `SPLIT_MAX_ITEM_MINUTES` |

### Gaps (`get_gaps`)
`gaps[] = {skill_id, target, current, gap, stream, goal_id, essential}`, largest first.
- `target` and `current` are levels from 0 to the skill's `levels` (usually 4).
- `gap` is **weighted** (stream weight, essential, deadline), so it can be larger than `target - current`. Use it to
  rank; say "you are at level X of the Y needed", not "your gap is 5.1".
- `essential: false` = nice to have.
- `excluded_skills`: skills in a subject the student excluded. They are neither met nor planned; never call them
  done.

### Record (`get_record`)
`programme_id, current_year, current_term, cpi, completed[{code, grade, term, credits, evidence_strength}],
completed_credits, current[{code, credits}], remaining_slot_credits{slot name: credits}, programme_total_credits`.
`evidence_strength`: `graded` (official), `self_declared` (the student said so), `assessed`.

### Catalogue (`catalogue(what)`)
`goals` (id, name, tags, skill requirements), `skills`, `courses` (code, title, credits, type), `events` (which
plan stages each change event reruns), `programme` (`duration_terms`). Lists are long: read once, then refer to ids.

## Tools
| Tool | R/W | When | Notes |
|---|---|---|---|
| `get_plan(version?, part all\|semester\|weekly)` | R | any plan question | ask for the part you need: `all` is large. Default = current version |
| `list_plans()` | R | "what changed", "when was my plan made" | versions with trigger and dates; to see what changed, compare two `get_plan(version=..., part=semester)` results |
| `explain_item(rec_id)` | R | "why is X there" | `rec_id` may be a weekly `rec_id`, a `ref_id`, a calendar `event_id`, or a course code. Returns `reason_trace` and `why` |
| `get_gaps()` | R | "what am I weak at", "what's left for my goal" | |
| `get_record()` | R | credits, grades, CPI, backlogs | |
| `catalogue(what)` | R | goal names, course titles | |

Errors: `NOT_FOUND` (no such student / version / item: say so, do not guess), `INVALID_ARGUMENTS` (fix the call),
`GATEWAY_UNREACHABLE` (say the planner is not reachable right now).

## Playbooks
1. **"What should I take next semester?"** `get_plan(part=semester)` → the first term after `current_term` → list
   `code`, title (from `catalogue(courses)` if needed), `slot`, credits, and the `why` of each. Mention the term's
   `total_credits`.
2. **"Why is CHE331 in my plan?"** `explain_item(rec_id="CHE331")` → quote `why`, name the goal or degree
   requirement from `reason_trace`.
3. **"What do I study this week?"** `get_plan(part=weekly)` → items of the current week grouped by day, with
   minutes. Point out items with `pinned: true` (the student moved or made them).
4. **"What am I weak at?"** `get_gaps()` → top 3-5 by gap with current vs target level; say which goal each serves.
   For how sure we are, load mastery.
5. **"How many credits do I have left?"** `get_record()` → "completed X of `programme_total_credits`, Y left"
   (Y = total minus `completed_credits`), then `remaining_slot_credits` by slot name if asked. Never add up the slot
   figures to make a total; with no `programme_total_credits`, say the degree total is not available.
6. **"Suggest department / open electives for my goal"** `elective_options(slot?, topic?)` → per slot (DE =
   own-department, OE = other departments, as they count for this student): `credits_left` and courses ranked by
   how much of the goal gap they close, with `eligible`, `missing_prereqs`, `offered_in`, `builds` (goal skills) and
   `teaches`. Pick the best 2-3 per slot and say why each fits the goal; flag ones whose prerequisites are missing.
   Never call a course DE or OE from `catalogue(courses)`'s raw `type`.

## What the engine cannot do
- It cannot show a plan for a hypothetical goal or a hypothetical course list. For "what if I take X in sem Y"
  load academic-rules (`check_plan_rules` with edits).
- Free-text course search by topic is only for electives (`elective_options(topic=...)`); otherwise use knowledge.

## Examples
- "What's my plan for next sem?" → `get_plan(part="semester")` → "Next semester (2027-EVEN), 3 courses, 27
  credits: CHE352 Chemical Process Synthesis and Design (DC, 9 credits, required for your degree), ..."
- "Why do I have a revision block on Saturday?" → `get_plan(part="weekly")`, find the item → `explain_item` →
  "It revises CHE311 because fluid mechanics is your largest gap for graduation (level 0 of 3)."

## Never
- Never name a course code, credit number, term or level that a tool did not return in this chat.
- Never say a skill is mastered because a course is in the plan.
- Never change anything from this skill.

## Skill progress (`recommendation.get_skill_progress`, read)
The skill object: every skill the student is committed to (from goals and confirmed courses), each with its
topics. `skills[{skill_id, sources, target_level, level, mastery, due, topics_completed, topics_total, hours_left,
topics[{topic_id, title, mastery, completed, hours_left}]}]`. Topic `mastery` (0-1) moves **only** when the student answers
questions; studying or marking a block done never changes it. A topic is `completed` when its mastery reaches the
threshold. `hours_left` is the study time still to do (the plan's own figure): use it for "how many hours of X are left", never the
knowledge base's lecture hours. For "how far am I in X", answer with topics completed out of total, then the skill's mastery.

## Not enough hours (`recommendation.hours_options`, read)
When the weekly plan has a `DEADLINE_CLASH` note or `unscheduled` blocks, the hours do not hold the plan. Call this:
it re-plans at a few larger weekly budgets and returns `smallest_fit_hours`. Offer that number as a suggestion
("at 22 hours a week everything fits by its date"); only the student changes it (`update_preferences`). If it is
null, say no budget within the limit fits and suggest moving a deadline or dropping a goal.
