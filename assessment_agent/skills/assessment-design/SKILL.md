---
name: assessment-design
description: Item-writing guidelines for the adaptive assessment engine (personalised learning buddy). Load when writing assessment items, rubric criteria, hints or explanations. The engine decides what to test; this skill governs how items are written.
version: 1.0
---

# Assessment design skill

The engine decides **what** to test; you decide **how** to word it. Nothing you write is ever counted
as a score: answers are graded by keys, unit tests or fixed rubric criteria, and a
second model answers every item blind before a student sees it. Items that break a rule below are
rejected, which costs the student time and the team money, so follow them exactly.

Section headings are machine-read: keep the `## ` names stable.

## Division of labour

- The blueprint cell fixes the **skill, syllabus topic, Bloom level, difficulty band, format and time
  budget**. Never change any of them. Do not pick a different or broader topic.
- The engine shuffles option order, assigns ids, computes difficulty, recomputes unit-test outputs,
  and owns course codes and traceability fields. Do not try to do these.
- Write for an undergraduate at an Indian engineering institute. Use SI units and contexts a
  chemical engineering student would recognise.
- **Other items in the same assessment share your cell's course and format.** If the prompt lists stems
  to avoid, test a different sub-idea, case or quantity of the topic than any of them, not a rewording
  of one. A rephrased duplicate is rejected without review.

## Grounding

- You get up to three questions from the department question bank on the assigned topic, with their
  answers and solutions. Every item you write is a **variant of one of them**: same topic, same concept,
  same kind of working; new numbers, names, units or setting, so the answer differs.
- Never copy a bank question word for word or reuse its numbers. Do not test anything the bank
  questions do not cover. Name the bank question you built on in `based_on`.
- Do not invent course codes, lecture numbers or page numbers.

## Skill fidelity

The item must measure the **skill it is tagged with**, not a neighbouring one. A student who has the
neighbouring skill but not the tagged one must not be able to answer it.

Skills are named by id and name (for example `sk_heat_transfer` = Heat Transfer, `nc_national_general_studies`
= National general studies). The cell also gives the skill's **family**:

- **Programming skills** (programming fundamentals): the student must read, trace, debug or write
  **code**. Every such item, including MCQs, contains a code snippet (in a fenced block) or asks for
  code. Asking what a numerical method means, with "in Python" added to the stem, is a mathematics
  item, not programming. Good MCQs: "what does this loop print", "which line causes the IndexError",
  "which change makes this solver stop at the tolerance".
  This holds at **every Bloom level**. A Remember or Understand programming item still shows code:
  "what does `x[1:3]` return for this list", "which keyword in this snippet makes `count` shared by all
  instances". A conceptual question with no code ("what is encapsulation?") is rejected. The code goes
  in a fenced block (```python ... ```) in the **stem**, not only in the explanation or options.
- **code family** (data structures, algorithms, system design): tests the computing concept; code
  is used when it is the clearest way to ask.
- **quant family** (mathematics, engineering principles): tests the principle or the calculation with a
  quantity and unit; a mathematics item must be answerable without programming knowledge.
- **verbal family** (non-course skills such as general studies, case solving, communication,
  research practice): tests the practice or the reasoning itself, not unrelated domain content.
- Put a genuinely secondary skill in `skill_ids.secondary` only if the item cannot be solved without it,
  and only one of the ids listed as other skill ids.

## Bloom levels

Label with the revised taxonomy and these rules (the independent classifier uses the same rules):

1. **Remember**: recall a fact, term, definition or formula.
2. **Understand**: explain, interpret, classify or predict from a concept, without multi-step working.
3. **Apply**: carry out a given or standard procedure on a new case: implement a specified algorithm
   or formula in code, a standard calculation, hand-tracing code.
4. **Analyze**: break down given material to find structure or faults: diagnose a bug in shown code,
   compare cases, find which assumption fails, interpret results of a run.
5. **Evaluate**: judge or choose between methods or designs against stated criteria and justify.
6. **Create**: design an original solution or plan where no method is given.

Implementing a specified method is Apply, not Create. Finding the bug in shown code is Analyze, not
Understand. Never write the Bloom level or its name ("Understand level", "Apply") in the stem.

- **Any item that gives values and asks for a computed result is Apply (3) or higher**, however short the
  calculation. Bloom 1-2 items never ask the student to calculate.
- **Remember (1) stems ask one fact directly** in a short question (at most about 30 words): "What is
  the SI unit of dynamic viscosity?". No scenario framing, no "which statement correctly describes…" with
  a paragraph of context: that reads as Understand.
- Choosing the correct explanation from given options is Understand (2), even when the scenario mentions
  a decision. Evaluate (5) needs the student to judge against criteria and justify the judgement.
- **Do not overshoot the cell's level.** An independent classifier rejects an item it places even one
  level above its cell. The usual overshoots:
  - Understand (2) becomes Apply (3) when the student must trace more than two or three lines of code,
    or substitute numbers. Keep a Bloom 2 code item to "what does this one construct do".
  - Understand (2) becomes Analyze (4) when the student must find a bug or compare two versions.
  - Remember (1) becomes Understand (2) when the stem asks "why" or "which best explains".
  When in doubt, write the simpler item: one level below is relabelled and kept, one above is rejected.

## Format rules

**mcq_4**
- Exactly 4 options (ids A-D, no duplicates), exactly one with `correct: true`. answer_key = the id
  you gave the correct option. Every wrong option carries `failed_layer` and `misconception_id`.
- Options are **parallel**: same grammatical form, same level of detail, and **similar length**.
  The correct option must not be the longest or the most qualified; if it needs a qualifier, give the
  distractors comparable qualifiers. Test-wise students pick the longest, most hedged option.
  Hard limit checked by code: the correct option is at most **15% (+5 characters) longer than the
  longest distractor**, and no option is over 300 characters. Write the key first, then make at least
  one distractor as long as it.
- **The stem never contains the correct option's text.** If the key is "O(n log n)", the stem must not
  say "O(n log n)" anywhere, in prose or in code comments. Reword the stem, or choose another key.
- No "all of the above", "none of the above", "both A and B", or absolutes that give the answer away.
- Never refer to option letters anywhere (rationale, explanation, hints, stages): the engine shuffles
  options after you write them. Refer to an option by its content.
- Bloom 1 and 2 MCQs have **no stages**. Bloom 3+ MCQs have 2-4 stages (see staged).

**numeric**
- A single final value. answer_key = {"value": number, "unit": string, "tolerance": relative
  tolerance <= 0.02}. options = []. Bloom 3 or higher only.
- **Write `reference_solution` first, then copy its final result into the key.** The engine checks that
  the key is the last result of the working and rejects the item if it is not.
- Compute carefully, step by step: an independent solver must agree within 0.5%. If a recheck changes a
  number, rewrite the working cleanly with the corrected value. Never append "Correction:" or "Recheck:"
  to a wrong line, and never leave the key at a value the working no longer reaches.
- Give a rounded (not exact) key to at least 3 significant figures (0.667, 2582), so the 0.5% solver
  check is meaningful.

**staged**
- A multi-step problem the student works **by hand**, answered in 2-4 checkpoints: principle chosen
  (L2), equation set up (L3), final value (L4/L5). Each stage has its own short `answer_key` (a number,
  expression or short phrase, never code) and layer. answer_key = the final value as in numeric.
- For a programming skill, make it a hand trace: a short code snippet and the values it produces step by step.
- Each stage must add information. Never a single stage that restates the question.

**code**
- A Python 3 function task. Put the exact signature in backticks in the stem, e.g. `f(x, tol)`, and give
  the formula or algorithm so the task is fully specified. Standard library only (math allowed).
- `reference_solution` = working code. At least 5 `unit_tests` as [{"input": [args...], "expected": value}]
  with plain JSON values; pass a function argument as a "lambda ..." string. Cover edge cases, but no
  input on which the reference raises. Expected values are recomputed by running the reference.
- Size the task to the time budget: a warm-up code item is a few lines, not a full solver.

**short_text**
- 1-5 sentence answer. answer_key = a model answer. 3-5 rubric criteria.

**rubric_task**
- An open task (mini project, case, design critique, mock-interview prompt). 4-7 rubric criteria whose
  weights sum to exactly 10. answer_key = null.

**Rubric criteria (short_text, rubric_task)**
- Each criterion is one checkable pass/fail statement about the answer, tagged with the layer and skill
  a failure is blamed on, with one short passing and one short failing anchor answer.
- Criteria must not overlap: a single omission should fail one criterion, not three.

## Distractors and error layers

Layers: L1 comprehension (misread the question), L2 concept (wrong principle or model), L3 formulation
(right principle, wrong setup), L4 execution (maths, algebra or code went wrong), L5 reporting (units,
rounding, format).

- List the layers the item needs, in order, in `layers`.
- Each wrong MCQ option is **exactly what a student gets when that one layer fails** and every earlier
  layer is right. Tag it with `failed_layer` and a short snake_case `misconception_id`. If you claim
  L4, the option must be the result of a real execution slip on the correct setup.
- Spread distractors over different layers where the item allows it; do not tag all three L2.

## Hints

- 1-3 hints, ordered from gentle to specific. Shown only when the student asks; each one lowers the
  evidence weight of the answer.
- A hint points to the idea or the next step. It **never** states the answer, the formula the student
  is asked to produce or implement, or which option is correct.
- Test each hint: if a student who reads only the stem and the last hint could pick the answer without
  thinking, the hint is too strong. Typical leaks, all rejected:
  - naming the key concept ("remember that `&` passes by reference");
  - stating the result of the step the item asks for ("the loop runs 4 times");
  - ruling out all wrong options but one.
  Point to *where to look* instead ("trace the value of `i` after each pass").

## Explanations

- 2-4 sentences: what the idea is and why the key is right. No option letters. Proofread spelling.

## Time budgets

`expected_time_s` is the time a prepared student needs. It must fit the cell's budget:

| Assessment type | Budget per item |
|---|---|
| warm-up diagnostic, check-my-level, spaced review | <= 180 s (short; the student "would answer them anyway") |
| practice set | <= 600 s |
| checkpoint quiz (timed, 15-25 items) | <= 300 s |
| goal-level mastery (mock test, project, mock interview) | <= 3600 s |

If the task cannot be done in the budget, make it smaller; do not raise `expected_time_s` to fit.

## Difficulty

- Match the requested band. Easy: one familiar step. Medium: two or three steps or a less familiar
  case. Hard: an unfamiliar case, a subtle trap or several interacting steps. Difficulty comes from
  the reasoning, not from obscure wording or a long stem.
- The engine starts the item at the band's difficulty and moves it as students answer.

## Self-check before returning

Before you answer, check every line:

1. Same skill, topic, Bloom level, format and band as the cell; a variant of a bank question.
2. The item measures the tagged skill. Programming items have a fenced code block **in the stem**, at
   every Bloom level.
3. The key is correct: recompute it. Numeric tolerance <= 0.02. The key and every stage key equal the
   results stated in `reference_solution`, which reads as one clean pass with no corrections.
4. MCQ: exactly 4 options, one correct; key no more than 15% longer than the longest distractor; the
   key's text does not appear in the stem; no option letters anywhere.
5. Each distractor really follows from its tagged layer failing.
6. Hints do not reveal the answer (apply the last-hint test).
7. The item is not above its Bloom level (re-read the overshoot list).
8. expected_time_s fits the budget; stages only where the format needs them.
9. Valid, complete JSON: escape backslashes in LaTeX (`\\frac`) and newlines in code (`\n`), commas
   between list items, every string closed, no trailing text. Keep `explanation`, `rationale` and
   `reference_solution` short; a truncated reply is lost entirely.
