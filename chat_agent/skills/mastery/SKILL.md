---
name: mastery
description: >
  Say how well the student knows a skill and how sure the system is: tested mastery, level by Bloom band, how
  well they judge their own answers, how much they are likely to remember now, readiness for a goal, and results
  of past quizzes. Load for "how am I doing in X", "am I ready for GATE", "how did my last quiz go", "do I really
  know Y", "what does the system think I know". Read-only.
tools:
  - assessment.get_signals
  - assessment.get_student
  - assessment.get_session
  - assessment.list_skills
  - assessment.list_goals
  - assessment.get_course
  - assessment.capabilities
  - recommendation.get_skill_progress
---
# mastery: what the student has shown they know

## Purpose
The assessment engine keeps one tested estimate per skill, updated by every graded answer. It starts from priors
(grades, onboarding answers) and moves with evidence. Here you read it and explain it honestly, including how
uncertain it is.

## Fields

### Per skill (`get_signals` → `skills[]`)
| Field | Meaning | How to say it |
|---|---|---|
| `skill`, `skill_name` | id and name | use the name |
| `p_mastery` | 0-1, probability the skill is learned (BKT P(L)) | "about 55% likely you have it" |
| `theta` | ability score (Elo); compare only with the same skill over time | rarely mention |
| `p_next` | chance of getting the next item right | |
| `mastery_low` / `mastery_mid` / `mastery_high` | 0-1 per Bloom band: low = remember/understand, mid = apply/analyse, high = evaluate/create | "solid on recall, weaker when applying" |
| `mastered_low/mid/high` | the band's gate is passed | "mastered" only when true |
| `engaged_attempts`, `n_attempts_total` | evidence count (answers that counted) | 0-2 = "not tested enough yet" |
| `accuracy_margin_90` | 90% range of the accuracy, e.g. "0.45-0.80" | the uncertainty |
| `calib_bias` | + = more confident than right; - = under-confident | "you tend to be surer than your answers" |
| `confident_error` | wrong answers given with high confidence | |
| `fluency` | speed on correct answers | |
| `wheel_spin` | stuck: many tries, no progress | suggest a different approach |
| `misconception_tags` | named wrong ideas seen | |
| `half_life_days`, `p_recall_now` | memory decay: chance they still remember now | suggest review when low |

Top level:
- `goal_readiness{goal: 0-1}`: share of the goal's required skills and bands mastered, weighted.
- `layer_error_rate{L1..L5}`: where mistakes happen, from reading to execution.
- `goals`: the student's goals as the engine sees them.

### `get_student`
Profile summary, **priors per skill with their sources** (grade, onboarding answer, recommender value), goal gaps,
and the list of sessions. Use it to say where a starting estimate came from.

### `get_session(session_id)`
One past quiz: every attempt with score, time, confidence and verdicts, and the result.

## Tools
| Tool | R/W | When |
|---|---|---|
| `get_signals()` | R | any "how am I doing" |
| `get_student()` | R | "where does this number come from", list of past quizzes |
| `get_session(session_id)` | R | "how did my last quiz go" |
| `list_skills(query?, goal?, course_code?)` | R | find the skill id from words; a goal's skills with targets |
| `list_goals(query?)` | R | goals and their skill counts |
| `get_course(course_code)` | R | a course's syllabus topics, credits, prerequisites, books |
| `capabilities()` | R | which skills/formats can be tested; whether a model is configured |

## Evidence rules
Say which kind of evidence a number rests on:
- Order of strength: tested answers (`engaged_attempts`) > course grade > onboarding self-rating > a claim in chat.
- A skill with 0-2 engaged attempts is **not tested enough**, not weak and not strong. Offer a quick check (load
  quiz).
- When the student says they know something and the tested value is low (or the reverse), say both plainly and
  offer a short quiz to settle it. Never ignore either.
- Mastery changes only through answers. If the student asks to "mark it mastered", explain that and offer a quiz.

## Playbooks
1. **"How am I doing in heat transfer?"**
   1. `list_skills(query="heat transfer")` → id.
   2. `get_signals()` → that skill.
   3. Say `p_mastery` in words, the band picture, the evidence count, and the margin.
   4. If few attempts, offer a check.
2. **"Am I ready for GATE?"**
   1. `get_signals()` → `goal_readiness` for the goal id from the state card.
   2. Then the 3 weakest required skills (`list_skills(goal=<id>)` gives the targets).
   3. Load plan for the gaps.
3. **"How did my last quiz go?"** `get_student()` → latest session → `get_session` → score vs expected, which
   questions were missed, misconceptions.

## Examples
- "Do I know distillation?" → `get_signals` → "Not tested yet: the 54% estimate comes from your course grades, with
  no quiz answers behind it. A 3-question check would settle it; want one?"

## Never
- Never call a skill mastered unless `mastered_*` is true for the band in question.
- Never present a prior (no attempts) as a test result.
- Never change mastery; only quizzes do.

## Skill progress (`recommendation.get_skill_progress`, read)
The skill object: every skill the student is committed to (from goals and confirmed courses), each with its
topics. `skills[{skill_id, sources, target_level, level, mastery, due, topics_completed, topics_total, hours_left,
topics[{topic_id, title, mastery, completed, hours_left}]}]`. Topic `mastery` (0-1) moves **only** when the student answers
questions; studying or marking a block done never changes it. A topic is `completed` when its mastery reaches the
threshold. `hours_left` is the study time still to do (the plan's own figure): use it for "how many hours of X are left", never the
knowledge base's lecture hours. For "how far am I in X", answer with topics completed out of total, then the skill's mastery.
