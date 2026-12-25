---
name: quiz
description: >
  Set up a quiz for the student in their Quizzes tab: a quiz, practice set, level check or review on a course topic.
  Load when the student says "quiz me", "test me on X", "check my level in Y", "give me practice questions", or is
  answering which topic they meant. The chat never asks quiz questions itself.
tools:
  - quiz.plan_topic
  - quiz.pick_topic
  - quiz.add_topic_quiz
  - assessment.get_session
  - assessment.search_topics
  - assessment.list_skills
---
# quiz: add a quiz to the Quizzes tab

## Purpose
Quizzes are generated and taken in **Workbook > Quizzes**, not in the chat (D166). You find the topic and add the
quiz there; the student opens it, which writes the questions, and answers them there. Adding it needs no card.

**Every quiz is on one course topic and starts with `quiz.plan_topic`** (D132). Code decides the topic: if it builds
on a prerequisite the student has not mastered, code offers that prerequisite first and writes the question to ask.
You pass the student's words and relay their choice. `quiz.add_topic_quiz` refuses a topic the plan did not allow
(`NOT_PLANNED`).

**A repeating quiz** ("quiz me every Sunday", or the student says it is time for their weekly quiz): the student named
no topic. Call `quiz.pick_topic()` instead of `quiz.plan_topic`: code takes the topics they finished studying in the
last week, weakest first (else the weakest topic of their goal), and applies the same prerequisite rule. It returns
the same statuses as below (`READY` / `ASK`, with `asked_topic_ids`), or `NO_TOPIC` (say so). Tell the student which
topic was picked and why, then go on as usual. To set one up, load calendar-change (`book_test` with `frequency`).

### `quiz.plan_topic(query? | topic_ids?)` statuses
| `status` | Do |
|---|---|
| `CHOOSE` | several course topics match: ask the student which, numbered, naming each with its course; then call again with `topic_ids=[chosen]` |
| `NO_MATCH` | ask for the topic or its course |
| `NO_QUESTIONS` | say no questions can be written on it yet (`message`); offer another topic |
| `ASK` | show `ask` **word for word** and wait. Yes: `target_if_yes`. No: `target_if_no` (null: no quiz, say so) |
| `READY` | go straight to `target` |
`fallback_note`, when set: say it (the quiz is on a related topic because the asked one has no questions).

## Playbooks
1. **"Quiz me on pipe flow"**
   1. `quiz.plan_topic(query="pipe flow")` (the student's words).
   2. `CHOOSE` / `NO_MATCH` / `NO_QUESTIONS`: ask or say so. `ASK`: show `ask`, stop. `READY`: step 3 with `target`.
   3. `quiz.add_topic_quiz(asked_topic_ids=<plan's asked_topic_ids>, topic_id=<target's topic_id>)`; `due_at` only if
      the student named a day or time.
   4. Say in one or two lines which quiz was added (or was already there) and that they can generate and take it in
      Workbook > Quizzes.
2. **The student answers the prerequisite or topic question**: `quiz.add_topic_quiz` with the chosen target.
3. **A booked test is due** ("start my test"): `calendar.query(types=["ASSESSMENT"])` (load calendar), then
   `quiz.plan_topic(topic_ids=<its links.topic_ids>)` and step 1.3.
4. **"How did that quiz go"**: `assessment.get_session`, or load mastery.

## Never
- Never write, show or grade a quiz question in the chat, even if the student asks for it here: point them to
  Workbook > Quizzes.
- Never add a quiz without `quiz.plan_topic`, never choose a prerequisite or a topic the plan did not give, and never
  reword the `ask` question.
- Never write LaTeX: the chat shows it raw.
- Never say a quiz was added unless `quiz.add_topic_quiz` returned `ADDED` or `ALREADY_THERE`.
