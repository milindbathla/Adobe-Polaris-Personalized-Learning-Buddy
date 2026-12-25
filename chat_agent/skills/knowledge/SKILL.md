---
name: knowledge
description: >
  Answer questions about the knowledge base itself, not the student's plan: what a course, skill, topic, goal,
  career or role is; which courses teach a skill ("machine learning courses", "which electives teach SQL"); where a
  topic is taught; prerequisites, when a course is offered, eligibility; academic rules ("how many credits can I
  take"); careers that fit the student; how two things are related; lectures that explain a concept ("explain
  Stirling's approximation", "why do tall buildings sway"). Load for any "what is / which courses / where / explain /
  how is X related to Y" question. Not for the student's own plan (plan) or changing anything.
tools:
  - knowledge.answer
---
# knowledge: answer from the knowledge base

## Purpose
`knowledge.answer` runs the knowledge-base retrieval: it works out what the question is about, finds the courses,
skills, topics, goals, careers, rules or lectures in the database, and returns each fact as one line with its source.
It is read-only and fast (well under a second, a few seconds for lecture search). The student's record, plan, pins,
mastery and goals are added by the server, so answers already say "you've done it", "in your plan", "needs X first".

**Electives.** A question about department or open electives ("good DEs for my goal", "ML open electives") is
answered from the recommender, not the retrieval: `ask_type` comes back `ELECTIVES`, each fact says whether the
course counts as a department elective (DE) or open elective (OE) for this student, credits left in that slot,
whether they can take it now and which goal skills it builds. Group the reply by DE and OE.

The tool is always available; loading this skill only adds these instructions.

## Fields (`knowledge.answer` → `result`)
| Field | Meaning |
|---|---|
| `lead` | one framing line ("35 courses in my data teach Machine learning; the 5 closest to you:"). Use it as is. |
| `facts[]` | `{text, ref, type, flags, source, url}`: one fact per line, best first. `text` is already worded. |
| `facts[].flags` | `inferred` (from a syllabus, not a stated mapping), `rough_match`, `stale`, `pending_reference` |
| `truncated` | `{shown, total}` when only the closest ones are listed |
| `ambiguous` | `{options[{label, ref, type}]}`: the words matched several things; ask which one |
| `empty`, `empty_text` | nothing found: `NOT_IN_KB`, `NOT_INGESTED_YET`, ... and a sentence saying so |
| `ask_type`, `plan` | what kind of answer was given (WHO_TEACHES, MATERIAL, RULE, EXPLORE, ...) |

## Tools
- `knowledge.answer(question, subjects?, ask_type?, interests?, slot?, courses?, general?, rule_topic?)`. Read. Call it for any
  question about courses, skills, careers, rules or concepts; nothing is looked up for you before your first step.
  - `question`: the student's question. Write it so it stands alone: for "the second one", "it" or
    "that course", name the exact course or option from the earlier answer (code and title). A message that mixes
    several things ("and its prerequisites, and is it offered next sem?") is two calls.
  - `subjects`: the things asked about as the student named them, e.g. `["machine learning"]`. Leave out a
    department or programme name that only narrows the question ("in chemical engineering"): it is not a subject.
  - You read the student's words; the tool matches none. Pass what you understood as arguments: `department` (FACULTY: unit code
    or exact name) and `topic` (FACULTY: research keywords), `explain` (true for why / how / explain), `provider` and `video`
    (RESOURCES / MATERIAL), `scope` (DEADLINE: week, month, sem, semester, term, year), `rule_topic="degree_total"` (credits
    needed to graduate), `parity` / `kind` for electives and opportunities. Leave an argument out when the student did not say it.
  - `ask_type`: you choose it from the question (see the tool's list). Set `WHO_TEACHES` for "which courses / electives / subjects
    teach X", **never `EXPLORE`** for those: `EXPLORE` suggests careers. Set `EXPLORE` only for careers or jobs.
    `MATERIAL` for "explain / why / how does" questions about a concept. `FACULTY` for professors, faculty,
    research areas, and research opportunities/labs/projects (returned as anonymized IDs `prof_XXXX`; course-instructor
    assignments are not in the DB — do not use `DEADLINE` or `RESOURCES` for research queries).
  - `slot` (DE or OE) and `ELECTIVES`: for "electives for me". `courses` with `SLOT`: "is CHE657 a DE for me?".
  - `rule_topic`: with `RULE`, the topic from the tool's list when one fits (max_credits, failed_or_repeat, minor, ...).
  - `general`: true when it only asks what something is or how it works, and names no course, rule, date, credit or
    part of the student's record.
  - `interests`: for career questions, what `recall_memory` returns about the student's interests (their words).
  - Errors: `RETRIEVAL_UNAVAILABLE` (the knowledge database is not reachable: say you can't look that up right now).

## Playbooks
1. **Which courses teach X**: `knowledge.answer(question, subjects=[X], ask_type="WHO_TEACHES")`. Say `lead`, then
   the fact lines as a numbered list. If `truncated`, offer the rest.
2. **Explain a concept**: `knowledge.answer(question, ask_type="MATERIAL")`. Explain in 2-4 sentences from the
   fact lines (they carry the lecture gist and why/how notes), then name the lectures with their links.
3. **Ambiguous**: ask one short question with the `ambiguous.options` labels as the choices. When the student
   answers ("the second one", or a label), call again with the label of the option they picked, in a question that stands alone.
4. **Careers that fit me**: `recall_memory("interests")` first, then `knowledge.answer(question, ask_type="EXPLORE",
   interests=[...])`. With no interests known, ask what they enjoy instead of guessing.
5. **Rules**: `knowledge.answer(question)` gives the rule text and its manual section; for "can I move course X to
   term Y" load academic-rules instead (it checks the student's actual plan).

## What it cannot do
- It does not change anything; a "take this course" request goes to plan-change.
- It knows only what is in the knowledge base. With `"backed": false`: if `"general_ok": true`, a short general
  explanation is allowed (no course codes, credits, dates, rules or anything about this institute or the student);
  code adds the "not from the database" label. If `"general_ok": false`, say only that the database does not have
  it; never fill in.

## Examples
- "tell some machine learning courses in chemical engineering" → subjects `["machine learning"]`, ask_type
  `WHO_TEACHES` (the department is not a subject).
- "explain stirling's approximation" → ask_type `MATERIAL`.
- "what jobs fit me" → `recall_memory`, then ask_type `EXPLORE` with the interests.
- "how is CHE211 related to CHE331" → no ask_type (it works out RELATION_PATH).

## Never
- Never state a course code, number, rule or lecture that is not in `facts`, `lead` or `empty_text`.
- Never answer a courses question with careers, or the other way round.
