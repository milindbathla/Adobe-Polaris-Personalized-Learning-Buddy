---
name: onboarding
description: >
  Get a new student started: their past courses and grades, choosing a goal, rating topics they know, and saying how
  many hours a week they can study. Load when the student is new, when a tool answers GOAL_NEEDED or the
  weekly plan is empty for want of study hours, or when they want to pick or change their starting point.
tools:
  - recommendation.get_record
  - recommendation.update_record
  - recommendation.catalogue
  - recommendation.switch_goal
  - recommendation.add_short_goal
  - recommendation.rating_topics
  - recommendation.update_preferences
  - recommendation.get_plan
  - recommendation.replan
---
# onboarding: from a new student to a first plan

## Purpose
Get a new student from nothing to a first plan, in five steps.

## The order
1. **History.** Past courses and grades go in with `update_record(completed=[{code, grade, term}])`. A course the
   student finished but cannot give a grade for is sent without a grade (it counts as C+). Grades and courses set
   their starting mastery; nothing else is asked about them.
2. **Goal.** Until they choose one, planning, gaps, course locks and exam prep answer `GOAL_NEEDED`. When a tool does,
   do not retry it: tell the student in one sentence that they need a goal first and help them choose.
   - Long-term goal: look at `catalogue(what=goals)`, pick the closest goal from that list (never invent an id),
     ask one question if it is unclear, then `switch_goal`.
   - Short-term goal (a few skills by a date): `catalogue(what=skills)`, then `add_short_goal`.
   - If you can't tell which they mean, ask in their terms, never naming a tool: "your main goal, the direction your
     whole plan works towards, or a short-term goal for the next few weeks?"
   - A goal can also be chosen on the goal-selection screen (TODO(UI): that screen does not exist yet).
3. **Topics they know.** Right after the goal is set, its first check: what they already know of the goal's own
   skills (not the degree's; their grades cover those). Call `rating_topics`; if it lists topics, do not ask for
   ratings in chat: tell the student to open the rating screen (`/goals/rate`), where every topic is shown at once
   with a 0 (never seen it) to 5 (very confident) slider. An empty list means nothing is left to rate. Never ask
   about a topic in a course they are taking now.
4. **Courses.** Then the course plan, before the week or anything else. Offer to plan their courses around the
   goal. When they say yes, or ask for their courses or semester plan in any words, `replan(event=plan.requested)`
   and tell them the courses it chose, term by term. Never answer "there is no plan yet" with a goal card: the goal
   is set, the plan is what is missing.
5. **Study hours.** Until they say how many hours a week they can study, nothing is scheduled: the weekly plan comes
   back empty (the semester plan is unaffected). When it is empty, ask once, then `update_preferences(patch={hours_per_week})`
   (TODO(UI): a study-hours field in settings).

## Never
- Retry a tool that answered `GOAL_NEEDED` before the student has answered.
- Invent a goal, skill or topic id.
- Ask for ratings on topics of courses the student is taking now.
- Say a rating or grade makes a topic "done": only questions do.

## Rules
- Mastery changes only when the student answers questions. Ratings and grades are starting points, kept below the
  mastery bar; the first quiz result on a skill replaces them, up or down. Say so if the student asks why a topic
  is not "done".
- A plan is the course choice per semester; a schedule is the weekly study blocks. Say which one you mean.
- Switching goal keeps what they already know. Ask ratings only for skills with no grade or quiz yet.
