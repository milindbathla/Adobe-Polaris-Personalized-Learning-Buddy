# Assessment engine (`assessment_agent/`)

This engine writes adaptive assessments for a student, checks them, serves them, grades the answers and
turns each answer into mastery signals (BKT, Elo, Bloom-band mastery, calibration, half-life).

It follows one rule: **the engine decides what to test, and the LLM decides how to word it.** Every score
and signal is computed by code. The LLM never writes a score.

---

## 1. Scope today: retrieval returns topics only

The **only** thing retrieved from a knowledge source is the **syllabus topic list of a course**. Everything
else an item contains is written by the LLM.

| Comes from retrieval (deterministic)                                          | Written by the LLM                                                          |
| ----------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| Course code and title                                                         | Question stem                                                               |
| Syllabus topics (split from the catalogue's `Content` column)                 | Options, distractors, misconception tags and rationales                     |
| Credits, prerequisite and reference-book string (context only)                | Answer key (option id, numeric value with unit and tolerance, model answer) |
| Which survey skills a course can evidence (`COURSE_SKILLS`, a reviewed table) | Stages (checkpoints) and their keys                                         |
|                                                                               | Rubric criteria with pass/fail anchors                                      |
|                                                                               | Unit tests and reference solution (code items)                              |
|                                                                               | Hints, explanation, `textbook_ref`, expected time, difficulty estimate      |

Every item is a **variant of a question-bank question** on its topic (`kb.source_question`, `writer.py`, D118):
a topic with no bank question gets no item. A second model acts as **checker** (it answers each item blind) and
the LLM is the **judge** for open answers. Its outputs there are verdicts that code turns into
pass/fail or credit. They never become scores directly.

**Source:** `data/ChE_Courses_with_Prerequisites - ChE Courses.csv` (45 courses), loaded by
`course_kb.load_course_csv`. Each course becomes one `Chunk` with `source_type = "course_topics"`.
Course notes are private, so items are built on **standard textbook knowledge of one named syllabus
topic**. The validator then checks that topic against the syllabus. It cannot check the content against
course material, because we have none.

### What is in the code but outside the topics-only scope

| Feature | Where | Status under topics-only |
|---|---|---|
| Richer KB chunks (course notes, NPTEL/OCW, roadmaps) | `KnowledgeBase.load(path=...)`, CLI `--kb` | Not used. Leave `--kb` unset. |
| Built-in skill outlines | `taxonomy.SKILL_OUTLINES` | Fallback for a skill with no course chunk. Today that is only **`dsa`**, which has no ChE course. This is fixed text, not retrieval, and exports flag such items as `grounded_on_builtin_outline_only`. |

---

## 2. Pipeline

```
survey profile ──► priors ──► blueprint ──► topic choice ──► bank variants, written ──► checked blind ──► band b0
 (profile.py)   (pooled Beta) (blueprint.py) (topic_planner)  (writer.py, 1 call/topic)  (1 call/topic)
                                                                                                       │
     signals ◄── engine update ◄── grading ◄── student answer ◄── next_item (adaptive / fixed) ◄────────┘
   (signals.py)    (engine.py)    (grading.py)                      (service.py sessions)
```

| Step | Deterministic or LLM | Module |
|---|---|---|
| 1. Profile → per-skill prior P(L0) | Deterministic | `profile.py` |
| 2. Blueprint: skill × Bloom × difficulty band × format × count | Deterministic | `blueprint.py` |
| 3. Topic per slot: least-used syllabus topic of the pinned course | Deterministic | `topic_planner.py` |
| 4. Bank questions on the slot's topic (course first, up to 3, with answers and solutions) | Deterministic | `question_bank.py` |
| 5. One write call per topic group: every question a variant of a bank question | **LLM** (temperature `LLM_GEN_TEMPERATURE`) | `writer.py`, `prompts.write_prompt` |
| 6. Parse and own fields: id, shuffled options, `guess_c`, course, topic, `source_ref = bank:<id>`, Bloom from the slot | Deterministic | `schemas.item_from_llm`, `writer._build` |
| 7a. Format rules and repeated stems | Deterministic | `validator.format_checks`, `validator.jaccard` |
| 7b. Blind answer by a second model, compared with the key by code; one rewrite on a fault, then drop | **LLM** answer, decided by code | `writer.write_group`, `prompts.check_prompt` |
| 8. Starting difficulty b0 = the band's logit (easy −1, medium 0, hard +1); Elo moves it | Deterministic | `writer._build` |
| 9. Item selection inside a session | Deterministic | `service.next_item` |
| 10. Grading of keyed formats; unit tests for code | Deterministic | `grading.grade` |
| 10b. Open answers: two judge runs, a pass counts only with a verbatim quote | **LLM** verdicts, credit computed by code | `grading.judge_answer` |
| 11. Evidence weight, failure layer, Elo/BKT/mastery updates, signals | Deterministic | `engine.py`, `signals.py` |

Every untrusted text that reaches the LLM (topic chunks, items under review, student answers) is placed
inside `<data>…</data>`, and the system prompt says it is data only (`prompts.DATA_RULE`).

---

## 3. Module map

| File | Job |
|---|---|
| `config.py` | Env-driven LLM settings (`LLMSettings`) and every engine constant (placeholders, to be tuned). |
| `taxonomy.py` | Fixed vocabularies: skills, goals, goal→skill targets, Bloom, error layers, formats, assessment types. |
| `profile.py` | Survey form fields → `StudentProfile`, goal gaps, conflicts, pooled Beta prior per skill. |
| `course_kb.py` | Course catalogue CSV → topic-only `Chunk`s; `COURSE_SKILLS` map. |
| `knowledge_base.py` | `Chunk`, `KnowledgeBase` (load, retrieve, `match_topic`). |
| `topic_planner.py` | Rotates syllabus topics least-used first, so a student does not see the same topic twice. |
| `blueprint.py` | `Cell` and `build_blueprint` (gap-driven cells per assessment type). |
| `prompts.py` | Versioned prompts: write, check, judge, simulated student. |
| `skill_loader.py` + `skills/*/SKILL.md` | Item-writing and judging guidelines, served section by section and hashed into the prompt version. |
| `llm_client.py` | LiteLLM wrapper: model/key route pool, retries, JSON repair, usage accounting, embeddings. |
| `schemas.py` | `Item`, `Option`, `Stage`, `LayerSpec`, `RubricCriterion`; LLM-output parser; student view. |
| `writer.py` | Generation jobs: bank variants written per topic, checked blind by a second model (D118). |
| `validator.py` | Format rules, repeat check, code sandbox. |
| `grading.py` | Submission → evidence event; numeric/stage matching; LLM judge. |
| `engine.py` | Per-student `Engine`: one attempt → every signal; state (de)serialisation. |
| `signals.py` | Closed-form formulas: IRT, BKT, Elo, mastery, CBM calibration, blame, half-life, Brier. |
| `service.py` | `AssessmentService`, the stateful facade the Agent Gateway calls. |
| `store.py` | `AssessmentStore`: JSON files with atomic writes and per-student locks. |
| `__main__.py` | Batch CLI: profiles → `generate_items` jobs → CSVs. |
| `export.py` | Review CSVs (`questions.csv`, `rubrics.csv`, `blueprint.csv`, `summary.json`; one CSV per assessment). |
| `simulation.py` | Simulated student with hidden true parameters. |
| `tests/test_seed_generation.py` | Offline tests with a scripted fake LLM. |

---

## 4. Fixed vocabularies (`taxonomy.py`)

### 4.1 Skills (survey Q8)

| id | Name |
|---|---|
| `prog` | Programming Fundamentals (C / C++ / Python) |
| `dsa` | Data Structures & Algorithms |
| `math` | Mathematics, Probability, Statistics & Linear Algebra |
| `ml` | Machine Learning / Data Science |
| `core` | Core Engineering / Domain Technical Skills |
| `biz` | Business, Product Thinking, Case Solving & Finance |
| `research` | Research Methodology, Paper Reading & Technical Writing |
| `comm` | Communication, Leadership & Teamwork |

- Calculation-heavy skills (slip 0.10, others 0.05): `math`, `dsa`, `core`, `ml`.
- Prerequisite edges: `dsa ← prog, math`; `ml ← math, prog`; `core ← math`; `research ← comm`.

### 4.2 Goals and goal→skill targets (0 not needed … 3 strong)

| goal | prog | dsa | math | ml | core | biz | research | comm |
|---|---|---|---|---|---|---|---|---|
| `sde` | 3 | 3 | 1 | 1 | 0 | 0 | 0 | 2 |
| `ds_ai` | 2 | 2 | 3 | 3 | 0 | 1 | 1 | 2 |
| `quant` | 2 | 3 | 3 | 2 | 0 | 2 | 0 | 2 |
| `consult_pm` | 1 | 0 | 1 | 1 | 0 | 3 | 0 | 3 |
| `core` | 1 | 0 | 2 | 0 | 3 | 0 | 1 | 2 |
| `higher_studies` | 2 | 1 | 3 | 1 | 2 | 0 | 3 | 2 |
| `upsc` | 0 | 0 | 0 | 0 | 0 | 1 | 1 | 3 |
| `startup` | 2 | 1 | 0 | 1 | 0 | 3 | 0 | 3 |

Target → Bloom band needed: 1 → `low` (Bloom 1–2), 2 → `mid` (3–4), 3 → `high` (5–6).

### 4.3 Bloom levels

`1 Remember · 2 Understand · 3 Apply · 4 Analyze · 5 Evaluate · 6 Create`

### 4.4 Error layers

| Layer | Meaning |
|---|---|
| `L1` | Comprehension: misread what is asked |
| `L2` | Concept: picked the wrong principle or model |
| `L3` | Formulation: right principle, wrong setup |
| `L4` | Execution: maths, algebra or code went wrong |
| `L5` | Reporting: units, rounding, format |

### 4.5 Formats

| Format | Graded by | `guess_c` |
|---|---|---|
| `mcq_4` | Key (option id) | 0.25 |
| `numeric` | Key value ± tolerance (capped at 2%) | 0 |
| `staged` | Final value + per-stage keys | 0 |
| `code` | Unit tests (server-side only if `ASSESS_ENABLE_CODE_EXEC=1`, else the caller's sandbox) | 0 |
| `short_text` | LLM judge against ≥ 3 rubric criteria | 0 |
| `rubric_task` | LLM judge against ≥ 4 rubric criteria, weights sum to 10 | 0 |

### 4.6 Assessment types

| Type | Bloom | Items | Max s/item | Default serve | Purpose |
|---|---|---|---|---|---|
| `warmup` | 1–3 | 2–3 | 180 | `adaptive` | Diagnostic when a skill's module first opens. |
| `check_level` | 1–3 | 3–6 | 180 | `adaptive` | Optional "Check my level". |
| `practice` | 2–4 | 4–8 | 600 | `until_gate` | Runs until the mastery gate or wheel-spin fires. |
| `review` | 1–3 | 2–3 | 180 | `fixed` | Spaced review when predicted recall drops. |
| `checkpoint` | 2–5 | 15–25 | 300 | `fixed` | Timed mixed-skill quiz every 2 weeks. |
| `goal_mastery` | 4–6 | 1–3 | 3600 | `fixed` | Mock, project with rubric, or mock interview. |

---

## 5. Schemas

All are Python dataclasses today. Section 3 of `CLAUDE.md` plans a move to Pydantic and Postgres.

### 5.1 Retrieval: `Chunk` (`knowledge_base.py`)

One chunk per course. Under the topics-only scope, only these fields carry data:

| Field | Type | Example / note |
|---|---|---|
| `chunk_id` | str | `course:CHE212` (also the item's `source_ref`) |
| `skill_id` | str | First skill in `COURSE_SKILLS[code]`, default `core` |
| `skill_ids` | tuple[str] | Every skill the course can evidence, e.g. `("core", "prog")` |
| `title` | str | `HEAT TRANSFER` |
| `text` | str | `"CHE212 HEAT TRANSFER. Syllabus topics: …"` |
| `course_code` | str | `CHE212` |
| `topics` | tuple[str] | `("Modes of heat transfer (Conduction, convection, radiation)", "Boiling", "Heat Exchanger Design", …)` |
| `credits` | str | `3-0-3-0-12` |
| `prerequisite` | str | `None` |
| `references` | str | Reference books (raw text after "Course Reference:") |
| `source_type` | str | `course_topics` |
| `provider`, `origin` | str | Provenance; `origin` = `<csv name>#row<n>` |
| `module_id`, `url` | str | Empty (used only by richer chunk types) |

Retrieval rules (`KnowledgeBase.retrieve`):
1. If the blueprint cell pins a `course_code`, return that course's chunk only.
2. Otherwise rank chunks that ground the skill by source priority, then by token overlap with the query
   (`"<topic> <skill> bloom <n> <format>"`). Return the top 4.
3. A skill with no chunk gets the built-in outline `builtin:skill_outline:<skill>`.

`KnowledgeBase.match_topic(topic, chunk)` maps the topic the LLM cited back to a syllabus topic: exact or
substring match first, then token Jaccard ≥ 0.5. The result is stored as `item.topic_matched`.

### 5.2 Student input: survey profile (`profile.py`)

Input is the survey form (`docs/template_form_fields.json`; synthetic samples in
`data/student_state/samples/assessment/`). Fields the engine reads:

| Field | Values |
|---|---|
| `respondent_id` | Student id (the service overwrites it with the path id) |
| `programme` | `BTECH`, `BS`, `DOUBLE_MAJOR`, `DD_BTECH_MTECH`, `DD_BS_MS` |
| `year_of_study` | int |
| `department` | `CHE`, `CSE`, `EE`, … (mapped to a cluster such as `CORE_ENGG`) |
| `cpi` | `"8.9/10"`, `"89"` or a number (parsed to 0–10) |
| `goal_<goal>` | 0/1 for each goal in 4.2; `goal_undecided` 0/1 |
| `skill_<skill>_level` | 0–3, or an option code `NONE`/`BEGINNER`/`STRUGGLING`/`INTERMEDIATE`/`ADVANCED` |
| `skill_<skill>_evidence` | 0–3 (how strong the basis for the self-rating is) |
| `hours_band` | 1–5 → 2 / 4 / 7 / 10.5 / 14 h per week |
| `res_*` | 0/1 resource use (active vs passive share) |

Optional extensions (consented, user-shared evidence):

```json
"course_grades":    [{"skill": "dsa", "grade": "C", "years_ago": 1, "course_code": "ESC101"}],
"roadmap_progress": {"dsa": "checked"}
```

Unknown field names are kept in the profile but listed under `_unknown_fields` (and in the register response).

**`SkillPrior`** (per skill): `{skill, p_l0, n0, sources: [{layer, x, n}]}`, plus `theta0 = logit(p_l0)`.
It is a pooled Beta built from virtual answers:

| Source layer | x | n (virtual answers) |
|---|---|---|
| `subject_default` | Cohort mean of survey priors (≥ 10 students) else 0.35 | 2.0 |
| `survey` | Self-report shrunk toward the mean by ρ = 0.6 × evidence weight | 2.0 |
| `course_grade:<code>` | A .85, B .70, C .55, D .40, E/F .25 | 5.0 × 0.8^years_ago |
| `roadmap_checked` / `roadmap_done` | 0.6 / 0.4 | 2.0 / 1.0 |
| `prerequisites` (only when no direct source) | 0.8 × mean prerequisite posterior | 1.0 |

`p_l0 = Σ n·x / Σ n` and `n0 = Σ n`.

### 5.3 Blueprint: `Cell` (`blueprint.py`)

| Field | Type | Note |
|---|---|---|
| `student_id` | str | |
| `assessment_type` | str | Key of 4.6 |
| `skill` | str | Key of 4.1 |
| `bloom_level` | int 1–6 | |
| `difficulty_band` | `easy` \| `medium` \| `hard` | From the prior: < 0.35 easy, < 0.65 medium, else hard |
| `format` | str | Key of 4.5; rule-based (`choose_format`) |
| `count` | int | Items requested for this cell |
| `target_level` | int 0–3 | Highest goal target for the skill |
| `prior_p_l0` | float | |
| `reason` | str | Human-readable reason for the cell |
| `course_code` | str | Optional pin to one course's syllabus |
| `topic` | str | Syllabus topic chosen by the engine for this slot |
| `max_item_time_s` | int | 0 means "use the assessment type's budget" |
| `cell_id` | str | `"<type>:<skill>:b<bloom>:<band>:<format>[:<course>]"` |

A blueprint request with explicit cells (service `build_blueprint(cells=…)`):

```json
[{"skill": "core", "bloom_level": 3, "format": "staged", "course_code": "CHE212",
  "topics": ["Heat Exchanger Design"], "count": 2, "difficulty_band": "medium", "reason": "…"}]
```

`topics` must be on that course's syllabus and requires `course_code`. The response is a list of **slots**
(one per item, `count = 1`, with `topic` filled by the `TopicPlanner` and `topic_pool` kept).

### 5.4 What the LLM must return when writing an item (`prompts.GEN_SCHEMA`)

The prompt fixes course, topic, skill, and per slot the Bloom level, difficulty band, format and time budget, and
shows the bank questions. The writer returns `{"items": [...]}`, one object per slot with `slot`, `based_on` (the
bank question it varies), `stem`, `layers`, `reference_solution`, `stages`, `options` (each wrong one with
`misconception_id` and `failed_layer`), `answer_key`, `rubric`, `unit_tests`, `hints`, `expected_time_s` and
`explanation`. See `prompts.GEN_SCHEMA`.

### 5.5 Item bank: `Item` (`schemas.py`)

**Content fields (written by the LLM):**

| Field | Type |
|---|---|
| `stem` | str |
| `skill_secondary` | str \| null (dropped unless it is a valid, different skill) |
| `layers` | `list[LayerSpec{layer, skill_id, description}]` |
| `options` | `list[Option{option_id, text, correct, misconception_id, failed_layer, rationale}]` |
| `answer_key` | Option id \| `{"value", "unit", "tolerance"}` \| text \| null |
| `stages` | `list[Stage{stage_id, prompt, layer, answer_key}]` |
| `rubric` | `list[RubricCriterion]` (below) |
| `unit_tests` | `list[dict]` |
| `reference_solution`, `explanation`, `hints`, `topic`, `textbook_ref`, `module_id` | str / list[str] |
| `expected_time_s` | float (default 60) |
| `difficulty_label` | `easy`/`medium`/`hard`, the LLM's own estimate (kept to measure generator calibration) |

**Fields owned by the engine (never taken from the LLM):**

| Field | How it is set |
|---|---|
| `item_id` | `"<skill>-b<bloom>-<format>-<sha1(stem)[:10]>"` |
| `version` | 1 at creation |
| `format`, `skill_primary`, `bloom_level` | From the cell. `bloom_level` may be relabelled one level down by the Bloom check. |
| Option order | Shuffled deterministically by stem and relabelled A–D, with the key remapped. Letters cited in explanations, hints and rationales are rewritten to match. |
| `course_code` | From the source chunk, never from the LLM |
| `source_ref` | Replaced by the first retrieved chunk if the LLM cited an unknown id |
| `topic_matched` | `KnowledgeBase.match_topic(topic, chunk)` |
| `guess_c` | 1/k for MCQ, otherwise 0 |
| `rapid_guess_s` | 10% of `expected_time_s` |
| `difficulty_b0`, `difficulty_b` | From `difficulty.calibrate_b0` |
| `n_responses`, `discrimination_a` | 0, 1.0 (placeholders for live calibration) |
| `status` | `draft` → `validated` \| `rejected` (also defined: `live`, `calibrated`, `retired`) |
| `gen_meta` | `{model, prompt_version, seed, chunk_ids, grounding, validator: {check: {ok, note, …}}, validator_model, difficulty_method, generation_attempt, bloom_original?, option_order?, …}` |
| `cell` | The blueprint cell the item was written for |

Bloom 1–2 MCQs have any stages removed.

**`RubricCriterion`:**

| Field | Note |
|---|---|
| `criterion_id` | `"<item_id>-c<n>"` |
| `version` | 1 |
| `text` | One checkable statement, judged pass/fail |
| `source_ref` | Rewritten to `"<chunk_id>#<topic>"` if it does not point at the item's course |
| `layer`, `skill_id`, `bloom_level`, `weight` | |
| `anchor_pass`, `anchor_fail` | Short example answers |
| `author` | `llm:<model>` |
| `validated_by` | `validator:pass` \| `validator:fail` |

**Student view** (`schemas.student_view`, the only form a student or relaying agent sees):
`item_id, version, format, stem, skill, bloom_level, topic, course_code, expected_time_s,
options[{option_id, text}], stages[{stage_id, prompt}], n_hints, answer_unit, rubric_criteria[text]`.
It contains no keys, tags, tests, rationales, anchors or weights.

### 5.6 Checks (`validator.format_checks`, `writer._disagreement`)

Code checks the form (stem length, layers, 4 options with one correct and tagged distractors, key not the longest
option and not in the stem, numeric key shape, 2–4 stages where needed, code tests, rubric size, anchors and
weights, time budget) and repeated stems (word-trigram Jaccard ≥ 0.85). The checker model then answers blind,
with the bank questions and their solutions:

```jsonc
{"answers": [{"slot": 0, "working": "short working", "answer": "option id | final number | empty",
              "problem": "empty when the question is sound"}]}
```

MCQ: the option id must equal the key. Numeric and staged: within 0.5%. Code and open formats: `problem` must be
empty (the checker judged the solution, tests and rubric); code items also run their tests when
`ASSESS_ENABLE_CODE_EXEC=1`. Any fault gets one rewrite and one re-check, then the slot is reported failed.

### 5.8 Submission (input to `submit_attempt`)

| Field | Used for |
|---|---|
| `option_chosen` | MCQ |
| `answer_value`, `answer_unit` | numeric / staged final value |
| `stage_answers` | `{"S1": "...", ...}` for staged items |
| `code` or `test_results` | code (`test_results` = `[bool, …]` from the caller's sandbox) |
| `answer_raw` | short_text / rubric_task answer text (also the raw record for any format) |
| `scratchpad` | Rough work, used by the judge to find the failing step |
| `confidence` | 1 \| 2 \| 3 (certainty-based marking) |
| `hints_requested` | int |
| `restate_choice_correct` | bool, optional restate check after a wrong answer |
| `response_time_s`, or `t_shown` + `t_submitted` | Time on the item (`t_shown` defaults to when it was served) |

**Judge** (`skills/llm-judge/SKILL.md`, two runs at temperature 0) returns:

```json
{"verdicts": [{"criterion_id": "…", "verdict": "pass", "quote": "verbatim from the answer",
               "source": "answer", "confidence": "high"}],
 "first_failing_layer": "L3", "failing_quote": "…", "injection_detected": false}
```

A pass counts only if its quote appears verbatim in the answer or scratchpad. Per-criterion credit is
1 (both runs pass), 0.5 (one run) or 0. Score = Σ weight × credit / Σ weight. Judge disagreement halves
the evidence weight.

### 5.9 Attempt record (one per answered item, inside the session)

`attempt_id, seq, item_id, item_version, context, p_hat, p_hat_frozen, selection_rule`, plus the raw evidence
(`response_time_s, t_shown, t_submitted, option_chosen, answer_raw, scratchpad, stage_results, test_results,
final_correct, criterion_credit, judge_agree, judge_runs, hints_requested, confidence, …`), plus everything the
engine computes:

| Field | Meaning |
|---|---|
| `rapid_guess` | `response_time_s ≤ rapid_guess_s` |
| `score` | 0–1: key match, share of unit tests passed, or weighted rubric credit |
| `evidence_weight` | w = e·h·k·j: e = 0 if rapid guess; h = 0.5^hints; k = 0.5 if correct at confidence 1; j = 0.5 if the judges disagree |
| `cbm_mark` | Certainty-based mark: conf 1 → (+1, 0), 2 → (+2, −2), 3 → (+3, −6) |
| `layer_results` | Per layer: `pass` / `fail` / `not observed` / `pass (inferred…)` |
| `failure_layer`, `layer_evidence` | First failed layer, from (in order) stages, the tagged distractor, rubric layers, a power-of-ten miss (L5), the restate check, else noisy-AND blame |
| `blame_distribution` | P(layer k failed first) ∝ (1 − p_k) Π_{j<k} p_j |
| `misconception` | Misconception id of the chosen distractor |
| `skill_updates` | Per skill: share (0.7 / 0.3 primary/secondary, or by blame), θ and P(L) before→after, band mastery before→after |
| `item_b_before`, `item_b_after` | Live item difficulty (Elo, item side) |
| `stop_check` | Why the session continues or stops |

### 5.10 Signals (`signals.py`, `Engine.snapshot`)

Predictions:
- `p_IRT = c + (1 − c) σ(θ − b)`, `p_BKT = P(L)(1 − S) + (1 − P(L)) c`, `p̂ = 0.5 p_IRT + 0.5 p_BKT`.
- When an item's layers span several skills: noisy-AND `p̂ = c + (1 − S − c) Π P(L_k)`.

Updates per attempt (weighted by w × share):
- Elo: `θ += w(y − P)/(1 + 0.05 n)`.
- BKT with T = 0.10, guess floored at 0.10 and capped at 0.30, P(L) kept in [0.001, 0.999]. Partial credit blends the right and wrong posteriors by y.
- Bloom-band mastery: `m ← (1 − 0.2w) m + 0.2 w y f`, where f = 0.7 if the answer took more than 1.5 × the expected time.

Per-skill snapshot fields: `theta, p_mastery, p_next, mastery_{low,mid,high}, mastered_{low,mid,high},
engaged_attempts, band_correct, calib_bias, brier, confident_error, open_confident_error_flag,
accuracy_margin_90, fluency, wheel_spin, misconception_tags, half_life_days, p_recall_now, n_attempts_total`.

- **Mastery gate** for a band: mastery ≥ 0.85, P(L) ≥ 0.95, ≥ 3 engaged attempts, ≥ 2 correct in the band, and no confident wrong open answer.
- **Wheel-spin:** 10 or more attempts without 3 correct in a row.
- **Half-life:** starts at 7 days, doubles on a correct review and halves on a wrong one; `p_recall = 2^(−days/h)`.
- **Goal readiness:** target-weighted share of the required skill × band cells that are mastered.
- **Learning gain:** mean(observed − frozen prediction) over engaged attempts, with a 95% interval. Learning is declared when the lower bound is above 0.

### 5.11 Session (`service.py`)

Serve rules:
- `adaptive`: the next item is the one whose p̂ is nearest (1 + c)/2. Stop when SE(θ) ≤ 1.1, or when |Δθ| < 0.05 on an engaged answer.
- `until_gate`: stop at the mastery gate (Mid band at most) or on wheel-spin.
- `fixed`: serve in pool order.

Every rule also stops at `max_items` or when the pool is exhausted.

```jsonc
{
  "session_id": "sess-…", "student_id": "…", "assessment_type": "practice", "context": "practice",
  "serve": "until_gate", "skill": "core", "min_items": 4, "max_items": 4,
  "pool": ["item ids"], "remaining": [...], "served": [...],
  "pending": {"item_id", "seq", "p_hat", "p_hat_frozen", "shown_at", "selection_rule"} | null,
  "attempts": [/* 5.9 */], "status": "open|finished",
  "expected_score_before": {"value", "margin", "of"},
  "created_at", "finished_at", "stop_reason", "items_served",
  "prompt_version", "judge_prompt_version",
  "result": {"items_served", "actual_score", "expected_score_served", "expected_score_before",
             "learning_gain", "rte_response_time_effort", "layer_error_rate", "goal_readiness",
             "checkpoint_outcome?": {"outcome": "strong|weak", "share", "rule"}}
}
```

### 5.12 Generation job

```json
{"job_id": "job-…", "kind": "generate_items", "student_id": "…", "status": "queued|running|done|failed",
 "created_at": "…", "finished_at": "…", "n_slots": 6, "done_slots": 6,
 "validated_item_ids": [], "rejected_item_ids": [], "failed_slots": ["cell ids"],
 "error": null, "prompt_version": "v1.2+skill-xxxxxxxx", "llm_usage": {}}
```

Each slot gets up to `max_tries` attempts (1–5, default 3). A failed attempt moves to the next unused
topic of the same course, so a retry does not hit the same wall.

### 5.13 Engine state (`engine_to_dict`, schema `assessment_engine_state/1`)

`{schema, student_id, states: {skill: {p_l, theta, n, mastery{low,mid,high}, band_correct, engaged,
open_confident_error}}, items: {item_id: {b, n}}, outcomes, conf_pairs, fluency_pairs, layer_wrong,
wrong_total, misconceptions, half_life, last_practice, frozen}`

### 5.14 Storage layout (`store.py`, JSON today)

```
$ASSESSMENT_DATA_DIR (default assessment_agent/data)/
  students/{id}/profile.json            survey fields + extensions
  students/{id}/engine_state.json       5.13
  students/{id}/sessions/{sid}.json     5.11
  bank/{item_id}.json                   5.5 (validated and rejected, with verdicts)
  jobs/{job_id}.json                    5.12
```

Writes go to `*.tmp` and are then `os.replace`d. Ids are restricted to `[A-Za-z0-9_.:-]{1,128}`. One
lock per student. `CLAUDE.md` section 3 moves this store to the Postgres `assessment` schema behind the
same interface.

---

## 6. Service API (via the Agent Gateway, port 8100)

`AssessmentService` methods are exposed as agent tools and REST routes (`agent_gateway/app.py`,
`agent_gateway/tools.py`):

| Tool | REST | LLM? |
|---|---|---|
| `assessment.capabilities` | `GET /assessment/capabilities` | no |
| `assessment.get_course` | `GET /assessment/courses/{course_code}` (topics, credits, prereq, references) | no |
| `assessment.register_student` | `PUT /assessment/students/{id}` | no |
| `assessment.get_student` | `GET /assessment/students/{id}` (summary, priors, gaps, sessions) | no |
| `assessment.get_signals` | `GET /assessment/students/{id}/signals` | no |
| `assessment.build_blueprint` | `POST /assessment/students/{id}/blueprints` → slots | no |
| `assessment.generate_items` | `POST /assessment/students/{id}/generation-jobs` (202, background) | **yes** |
| `assessment.get_job` | `GET /assessment/jobs/{job_id}` | no |
| `assessment.list_items` | `GET /assessment/items` | no |
| `assessment.get_item` | `GET /assessment/items/{item_id}` (student view unless `include_key`) | no |
| `assessment.grade_open_answer` | `POST /assessment/items/{item_id}/judge` | **yes** |
| `assessment.start_session` | `POST /assessment/students/{id}/sessions` (201) | no |
| `assessment.get_session` | `GET …/sessions/{sid}` | no |
| `assessment.next_item` | `POST …/sessions/{sid}/next` | no |
| `assessment.submit_attempt` | `POST …/sessions/{sid}/attempts` | only for open answers |
| `assessment.finish_session` | `POST …/sessions/{sid}/finish` | no |

Typical flow: `register_student` → `build_blueprint` → `generate_items` → poll `get_job` →
`start_session(item_ids=validated)` → loop `next_item` / `submit_attempt` → `finish_session` → `get_signals`.

Errors raise `ServiceError(code, message)` with these codes: `INVALID_REQUEST`, `ALREADY_EXISTS`,
`ITEM_NOT_SERVABLE`, `SESSION_CLOSED`, `NOT_SERVED`, `GRADING_ERROR`, `NOT_FOUND`.

---

## 7. Configuration

All LLM traffic goes through **LiteLLM** (`llm_client.py`). Keys live only in the gitignored `.env`.

| Variable | Default | Purpose |
|---|---|---|
| `LLM_MODEL` / `LLM_MODELS` | — | Generation model, or a comma-separated fallback chain |
| `LLM_API_KEY` / `LLM_API_KEYS` | — | Key, or a pool for rotation |
| `LLM_VALIDATOR_MODELS` / `LLM_VALIDATOR_API_KEYS` | same as generation | Separate checker/judge models, so generator and checker errors are not correlated |
| `LLM_API_BASE` | unset | |
| `LLM_REASONING_EFFORT` | `low` | |
| `LLM_TIMEOUT_S`, `LLM_MAX_RETRIES`, `LLM_MAX_WORKERS` | 90, 4, 4 | |
| `LLM_GEN_TEMPERATURE` | 0.7 | Checker and judge calls always use 0 |
| `LLM_PARSE_FAILURE_LOG` | unset | JSONL file for unparseable LLM output |
| `ASSESSMENT_DATA_DIR` | `assessment_agent/data` | Store root |
| `ASSESS_ENABLE_CODE_EXEC` | 0 | Run code unit tests server-side (subprocess, 10 s timeout) |
| `ASSESSMENT_SKILL_PATH`, `JUDGE_SKILL_PATH` | `skills/*/SKILL.md` | Override the guideline files |

Engine constants (BKT, Elo, mastery, prior weights, thresholds) are in `config.py`. They are placeholders
from the design doc, to be tuned on real logs. `PROMPT_VERSION_FULL` = `v1.2+skill-<sha1 of SKILL.md>`
is stored on every item, session and verdict, so any output can be traced to the exact prompt and guideline text.

---

## 8. Running

```bash
source .venv/bin/activate

# Blueprint + priors only, no LLM calls
python -m assessment_agent --dry-run

# Batch generation → out/assessment/{questions.csv, rubrics.csv, blueprint.csv, summary.json}
python -m assessment_agent \
    --profiles data/student_state/samples/assessment/sample_profiles.json \
    --types warmup,practice,goal_mastery --out out/assessment -v

# Offline tests (scripted fake LLM)
python -m pytest assessment_agent/tests -q
```

The batch CLI runs through `AssessmentService.generate_items`, so it uses `writer.py` and the question bank
from the database, like the Gateway.

---

## 9. Known gaps

- **Topic-only grounding cannot check content against course material.** The auditor judges keys against
  "standard textbook treatment" of the topic, which is an LLM judgement. Wrong keys are caught by the
  independent solver(s), not by retrieval.
- **`dsa` has no course in the ChE catalogue**, so `dsa` items fall back to the built-in outline.
- **Seed bank is active by default** even though retrieval scope is topics only (see section 1).
- `grading.response_time` and the service's fallback clock call `datetime.now()` instead of the injected
  clock that `CLAUDE.md` section 5 requires (the service accepts `clock=`, grading does not).
- Storage is still JSON files. The Postgres move (`CLAUDE.md` section 3) has not started for this engine.
- Design references: `assesment_engine.md`, `docs/Assessment Design LLM Curation, Evaluation Parameters and
  Signals (1).pdf`, `docs/assessment_non_course_evidence.md` (proposal for non-course skills).
