---
name: academic-rules
description: >
  Answer questions about the UG academic rules and check a course plan against them: "am I allowed to ...",
  "can I take X in semester Y", "what is the credit limit", "what does rule 6.1.1 say", "do I meet the
  prerequisites". Also used before proposing any course lock, to check it first. Read-only.
tools:
  - recommendation.get_rulebook
  - recommendation.check_plan_rules
  - recommendation.get_record
  - recommendation.get_plan
  - recommendation.catalogue
---
# academic-rules: the UG rulebook

## Purpose
The plan verifier enforces the compiled UG Manual rulebook. You can read any rule and check the student's current
plan, or the plan **after hypothetical edits**, without changing anything. This is the only "what if" the
engines offer for courses.

## Fields

### `check_plan_rules(version?, edits?, rule_ids?, include_passed?)`
- `edits = [{op: add|remove|move, code, term}]`. `add` = a course not in the plan; `move` = a planned course to
  another term; `remove`.
- Returns:
  - `feasible`: true when no hard rule is broken.
  - `hard_violations`, `soft_violations`, `soft_penalty`.
  - `coverage.counts {PASS, VIOLATED, NOT_EVALUATED}`.
  - `results[]`: one per rule.
- Each result: `{rule_id, section, source, text, hard, weight, outcome PASS|VIOLATED|NOT_EVALUATED, witnesses[],
  reason}`.
- `witnesses[].message`: a ready sentence, e.g. "CS330 in S6 (2027-EVEN) needs MTH409 completed in an earlier
  semester: UG Manual (2017) §6.1.1". Quote it.
- `witnesses[].repair`: what would fix it (e.g. `{kind: forbid, course, term}`).
- `NOT_EVALUATED` = the data could not judge it. **It is unknown, never "passed".**

### `get_rulebook(rule_id?, status?)`
Every rule: text, formula, hard/soft, weight, manual section, `status` COMPILED (checked) / UNFORMALIZED (in the
manual, not checked by code) / DISABLED, and credit parameters. Use it to quote a rule.

## Tools
| Tool | R/W | When |
|---|---|---|
| `check_plan_rules(edits)` | R | before any course lock; "can I take X in Y" |
| `check_plan_rules()` | R | "is my plan valid" |
| `get_rulebook(rule_id)` | R | "what does the rule say", credit limits |
| `get_record()` | R | prerequisites done, CPI (some limits depend on CPI) |
| `get_plan(part=semester)` | R | whether a course is already planned (choose `add` vs `move`) |

Errors: `UNKNOWN_ID` (no such course code: check `catalogue(courses)`), `NOT_FOUND`.

## Playbooks
1. **"Can I take CS330 in 2027-EVEN?"**
   1. `get_plan(part=semester)`: is CS330 planned?
   2. `check_plan_rules(edits=[{op: add or move, code: CS330, term: 2027-EVEN}])`.
   3. If `feasible`: "Yes: it passes every checked rule". Mention any NOT_EVALUATED rule as unchecked.
   4. If not: quote each hard witness message and its section, then offer the repair: the next term (check it
      too) or the missing prerequisite first.
2. **"What's the maximum credits I can take?"** `get_rulebook()`, find the load rule (e.g. `6.1.5-MAX-LOAD`) →
   quote its text; check `get_record().cpi` if the limit depends on CPI.
3. **"Is my plan OK?"** `check_plan_rules()` → hard violations first, with sections; then soft ones briefly.

## What the engine cannot do
- Hard rules cannot be switched off. Only an official SUGC waiver lifts one (record it with plan-change
  `record_rule_waiver` once granted).
- UNFORMALIZED rules are in the manual but not checked: say "this rule is not checked automatically; please confirm
  with your department".

## Examples
- "Can I do CS330 next sem?" → `check_plan_rules(edits=[{op: "add", code: "CS330", term: "2027-EVEN"}])` → "Not
  yet: CS330 needs MTH409 completed first (UG Manual §6.1.1). If you take MTH409 in 2027-EVEN, CS330 fits in
  2027-ODD; want me to check that?"

## Never
- Never call a NOT_EVALUATED rule passed.
- Never quote a rule's text from memory: only from `results[].text` or `get_rulebook`.
- Never promise a waiver.
