# Polaris recommendation system

The planner combines academic standing, goals, mastery and calendar constraints into a validated multi-semester course plan plus a rolling 2-week study schedule.

```
gap ─▶ candidates (G1–G6 + guardrails) ─▶ score ─┬─▶ semester solver (CP-SAT) ⇄ UG-rulebook verifier ─┐
                                                 └─▶ weekly slot packer ──────────────────────────────┴─▶ validator ─▶ commit + PlanDiff
```

## Layout

```
recommendation_system/
├── data/                      kb/*.json (sample students: data/student_state/samples/recommendation/{id}/*.json)
├── src/                       implementation (modules below)
├── tests/                     pytest suite
├── test_results/              local JSON reports for mapped test modules (ignored by Git)
├── run_recommender.py         launcher (counterpart of run_server.py)
└── __init__.py, __main__.py   re-export src/ API; `python -m recommendation_system`
```

The code lives in `src/` but is imported as `recommendation_system.src` (not a bare `src`), so it never
clashes with the Calendar Object's own `src` package when both are loaded in one process.

## Setup & run

The gateway uses the PostgreSQL store when configured. The engine builds its graph in memory. JSON examples below require separately provisioned student samples and reference data. Use the [root setup](../README.md) for the integrated application.

```bash
pip install -r recommendation_system/requirements.txt
python -m pytest recommendation_system/tests -q                      # local reports in recommendation_system/test_results/*.json
python recommendation_system/run_recommender.py S1024 --now 2027-02-15T08:00:00+05:30 --dry-run
python -m recommendation_system S1024 --now 2027-02-15T08:00:00+05:30 --dry-run
python -m recommendation_system S1024 --event calendar.changed       # writes plans.json + calendar.json
```

```python
from recommendation_system import JSONStore, ReplanOrchestrator
orch = ReplanOrchestrator(JSONStore("recommendation_system/data"))
res = orch.handle("S1024", "evidence.recorded", now)   # -> plan, diff, validation, stages_run, committed
```

## Module map (`src/`)

| Module | Spec feature |
|---|---|
| `models.py` | Pydantic schemas for KB, student state, plans (F1) |
| `storage.py` | `JSONStore`, `atomic_write_json` (`.tmp` + `os.replace`) (F1) |
| `graph.py` | `JSONGraphLoader` → prerequisite DAG, AND/OR trees, inverted indexes, integrity checks (F2) |
| `gap.py` | Weighted gap engine `max(0,T−L)·e·w_stream` (F3) |
| `candidates.py` | Generators G1–G6 + guardrails: mastered / prereq substitution / skip-ahead / sticky rejections (F4) |
| `scoring.py` | Deterministic scorer + weekly re-balancer: pairing, active share ≥ 50 %, diversity (F5) |
| `semester_solver.py` | OR-Tools CP-SAT, lexicographic by priority stack (F6A) |
| `calendar_view.py` | Read-only adapter over `calendar.json`; writes back planner `STUDY_BLOCK`s only |
| `weekly_scheduler.py` | Rolling 2-week packer: HARD-event prep, buffer, stream budgets (F6B) |
| `validator.py` | 7-point validator (F7) + check 8 `ug_rulebook` |
| `rulebook/` | UG Manual rules: DSL parser/evaluator, compile + lint, plan model, checker, strictness / waivers |
| `replan.py`, `plandiff.py` | Event → stage invalidation, bi-temporal commit, PlanDiff + explanations (F8) |

Bundled KB and external sample location: `data/kb/*.json` and `../data/student_state/samples/recommendation/S1024/*.json` (an external example student, with a CHE213 backlog and an SDE goal). `JSONStore(root, students_dir)` reads students from `students_dir`, or `<root>/students` when only a root is given (the tests copy both into that layout); the CLI takes `--data` and `--students`.

## UG rulebook verification (`src/rulebook/`)

`data/ug_rules.json` (UG Manual 2017, 83 rules) is an external source. The historical reference compilation reported 49 enabled formulas are parsed and
linted against the rulebook vocabulary (`python -m recommendation_system.src.rulebook` writes
`data/kb/rules/ug_rulebook.compiled.json` and a readable `ug_rulebook.lint.md`; exit 1 on any lint error). The
design follows VeriPlan (CHI '25) and Plan-Then-Verify (Applied Sciences 16(21):10828, 2026):

- **Verifier stage.** `check_plan(graph, profile, semester_plan, preferences)` builds a plan model (semesters
  numbered from programme start, history = completed courses, backlogs = `failed_courses`, credits × the KB's
  `credit_unit_factor`) and evaluates every rule deterministically under a step budget. Outcomes:
  PASS / VIOLATED (witness binding, measured values, plain message, manual section, repair) / WAIVED /
  NOT_EVALUATED / SKIPPED / ERROR.
- **No silent passes.** A rule whose data the KB cannot supply is NOT_EVALUATED: missing facts raise
  `MissingData`, and rules needing `complete_registration`, `compulsory_list` or `templates` run only when
  `rules.json → rulebook.capabilities` declares them. The placeholder KB declares none (20 of 49 rules are not
  judged); defaults taken from the manual are listed per rule as `assumed_facts`.
- **Refine loop.** `RecommendationEngine.stage_semester` solves, verifies, turns hard-violation repairs into
  solver nogoods (forbidden course-term pairs, tighter term caps, empty terms) and re-solves, at most
  `max_repair_iterations` (3) times. It keeps the plan with the fewest hard violations and logs every iteration in
  `semester_plan.verification`.
- **Validator.** Check 8 turns hard violations into blocking `UG_RULE_VIOLATION` issues (with `details`: rule,
  section, binding, repair) and soft ones into weighted `UG_RULE_WARNING`s (`report.warnings`, `soft_penalty`).
- **Flexibility.** Students re-weight or harden SOFT rules (`preferences.rule_settings`); HARD rules are lifted
  only by an SUGC waiver on the record (`profile.rule_waivers`, scoped by course/term), and only where the
  manual allows it (`waivable_by_sugc`).
- **Credit units.** The placeholder KB counts a course as ~4 credits; `credit_unit_factor: 2.7` maps its 24-credit
  term cap onto the manual's 65. A KB in institute units (`data/kb`) uses 1.0.

Service / gateway: `recommendation.get_rulebook`, `recommendation.check_plan_rules` (read-only, with hypothetical
`edits`), `recommendation.set_rule_settings`, `recommendation.record_rule_waiver`.

## Event → stages rerun

| Event | Stages |
|---|---|
| `initial`, `goal.changed`, `priority.reordered`, `profile.changed` | all |
| `evidence.recorded` | gap, candidates, score, weekly (semester plan kept) |
| `preferences.changed` | candidates, score, weekly |
| `calendar.changed` | weekly only |

## Decisions / additions beyond the spec

- **Term order:** `Y-EVEN` = Jan–May Y and `Y-ODD` = Jul–Dec Y, so `2027-EVEN → 2027-ODD → 2028-EVEN`. Terms remaining = `duration_terms − elapsed` (5 for the sample student).
- **Current term locked:** `profile.current_courses` are fixed in the current term (registration is closed). Open courses can still be added.
- **Slot fulfilment** uses deficit variables minimised first, so the solver reports `unmet_slot_credits` instead of failing on an infeasible catalogue.
- **Goal value is deadline-aware:** an elective or open course that finishes after the goal's target date counts × `late_goal_value_factor` (0.3).
- **Enrollment cap** (1 per term per stream) is applied to open courses.
- **Extra gap sources:** current-term courses (GRADUATION stream) and recently failed topics (remediation).
- **Prerequisite substitution** is recursive (depth ≤ 3) and skips assessments, which are diagnostic. Targeted practice on a failed topic is kept, and remediation units are scheduled first.
- **Calendar:** the Calendar Object is not implemented here. `calendar_view.py` reads `calendar.json` in its documented schema; a precomputed `free_slots` list in that file overrides window-based free time.
- New optional schema fields (all have defaults): `Topic.prereq_topics/intro`, `Resource.credits/quality/intro`, `content.assessments/opportunities`, `Profile.current_courses/terms_remaining/credit_cap_overrides`, `Preferences.study_windows/format_weights/rejected_items/completed_items`, `kb/rules.json` keys.

## Planning constraints and open decisions

Check prerequisite order, offerings, timetable clashes, pins and credit limits before accepting semester assignments. Preserve student-edited study blocks when repacking the weekly calendar. Validate generated events against the shared calendar schema. See [regression checks](tests/test_bugfixes.py) and [tested mastery](tests/test_tested_mastery.py).

Historical proposals included rolling topic mastery into skills, recording evidence for milestones, tracing credit limits to individual rules and requiring explicit approval for proposed changes. Verify current support before treating any of those as guarantees. Changes to proficiency levels, scoring evidence or goal schemas need compatibility checks across the planner, assessment engine and API.
