# Onboarding design

Onboarding is the first stage of **Assess → Personalize → Learn → Practice → Adapt → Demonstrate Mastery**. It
turns a new student into a record the engines can plan from:

- the profile (programme, year, CPI, course ledger);
- an accepted goal (or an explicit exploration profile);
- constraints and preferences (hours, credit cap, formats);
- evidence with honest labels, and the priors the assessment engine and the recommender start from;
- a versioned `assess.v1` handoff for the Personalize stage.

The behavioural spec is [skills/Assess_Agent_System_Prompt_onboarding.md](skills/Assess_Agent_System_Prompt_onboarding.md).
This document says how the code implements it, and where it deliberately differs.

## 1. Hard rule: no outbound calls

Onboarding makes **no network call of any kind**: no LLM, no embedding API, no local model server, no URL
fetch. Everything resolves against our Postgres:

| Need | How it is met without a model call |
|---|---|
| Similarity between a student's words and the KB (interests → careers, goal text → goals, resume line → skills) | `kb.concept_match()`, a SQL function. Lexical anchors (full text + trigram) are found first, then expanded over `kb.concept_neighbor`, a nearest-neighbour graph precomputed from the vectors **already stored** in Postgres (section 3). |
| Picking skills out of a resume | `kb.concept_mentions()`: whole-phrase matches of KB labels and aliases inside the text, in SQL. |
| Reading a gradesheet or resume | Local text extraction (`pypdf`, stdlib for DOCX and text), deterministic parsing, course codes checked against `kb.catalogue_course`. |
| Clarifying a vague goal | Template follow-ups per goal category (`flow.yaml`), options filled from the KB. The skill file's "queries from LLM" box becomes these templates. |
| Advantages and disadvantages of a goal | Computed facts: skill fit, essential gaps, estimated hours vs committed hours, catalogue coverage, placement insight sentences quoted by id. |
| Diagnostic questions | Only validated items already in `assessment.item`. No live generation (it would need a model). With no bank items the diagnostic is reported unavailable and the selection is handed to the assessment engine. |

The vectors were produced earlier, offline, by `ollama/nomic-embed-text` (`make careers-embed`,
`make search-embed`, `make research-embed`, `make nptel-embed`). Onboarding never embeds anything: a new
student's free text is placed in that vector space by its lexical anchors, not by a fresh embedding. The
neighbour graph is rebuilt by `python -m onboarding index` (also no model call) after any of those embed runs.

The full-session tests in `onboarding/tests/test_onboarding_db.py` block `socket.connect` to every non-local
address while they run, so a regression that reaches the network fails the suite.

## 2. The flow

One question per screen (spec rule 2.1). Every choice question has radio buttons or checkboxes, plus an
**Other** option with free text, and where it makes sense **None**, **Not sure** and **Skip**. Free text in
**Other** is kept verbatim and also resolved through `kb.concept_match()`, so it is never lost and never
forced onto a wrong option.

```text
Step 0  consent ................ consent to process uploads (spec 2.10). Declined -> manual entry only.
Step 1  academic framework ..... programme, year, current term
                                 gradesheet upload (or manual ledger) -> extracted summary -> confirm / correct
                                 resume upload (optional) -> projects, internships, PORs, skills -> confirm
                                 extracurriculars and interests (multi + Other)
Step 2  goal ................... "What are you working towards?"
         |-- I know it ......... free text -> concept_match(goal, track, career)
         |                       confident -> confirm; else -> category branch (max 2 rounds, spec 5)
         |-- rough idea ........ category: job | higher studies | business | competitive exam |
         |                       creative / sports / other
         |                       category detail templates (job role, company type, income band;
         |                       degree and region; business domain; exam) -> resolve
         `-- I don't know ...... interests I1..I3 + skills S1..S3 (prefilled from the resume)
                                 -> professions P1..P3 (careers ranked from interests + skills + PORs)
                                 -> goals linked to the chosen professions
Step 3  objective report ....... hours per week, credit cap next semester, formats (spec Screen 3)
Step 4  goal suggestions ....... up to 3 goals, each with computed advantages / disadvantages
                                 -> derived goal (+ optional second), target window, exploring / committed
Step 5  gap assessment ......... top 8 skills of the goal by weight: "which have you studied or used?"
                                 -> self-confidence 0 / 0.5 / 1 per selected skill (spec Screen 4)
                                 + evidence already mapped: grades, resume, PORs, internships, projects
Step 6  baseline ............... gates, diagnostic offer (D_k selection, 10-question cap, spec Screen 5/6)
Step 7  review and commit ...... report (spec Screen 7) -> write to the student record -> assess.v1 handoff
                                 -> Goal plan + Academic plan are built by the recommender from it
```

Pause, resume, edit and skip are supported: answers are stored per question; editing one invalidates the old
answer (bi-temporal) and re-runs only the steps that depend on it.

## 3. Similarity in Postgres

### 3.1 The concept index (derived, rebuilt by `python -m onboarding index`)

`kb.concept` is one row per thing a student's words can point at, all in one vector space:

| kind | from | engine id |
|---|---|---|
| `goal` | engine goal profiles (79) | `g_*`, `t1:G18`, `survey:quant`, ... |
| `track` | placement tracks | `track:SWE-02` (engine goal when one exists) |
| `career` | `kb.career` | `car_*` |
| `signal` | `kb.career_signal`: what a student says or does ("Enjoys chess openings ...") | points at a career |
| `skill` | the entity index skills (course, non-course, rubric members) | `sk_*`, `nc_*`, `cs_*` |
| `course` | catalogue courses | course code |
| `topic` | goal-workbook and engine topics | topic id |
| `research_area` | faculty interest labels (labels only, never faculty names) | interest key |
| `nptel_course` | NPTEL courses | course id |

Vectors are copied from the stored embedding tables. Only one embedding model is used (config
`onboarding.similarity.model`); rows from other models are ignored. An engine goal with no stored vector (the
`survey:*` merges) gets **no** vector edges: a mean of its requirement skills' vectors was tried and made those
goals hubs (cosine 0.73–0.79 to almost every concept), so they are reached by their words and their skills only.

`kb.concept_neighbor` keeps, for every concept, its top K neighbours **per target kind** (K =
`neighbors_per_kind`). Raw cosines of one model sit in a narrow band (kept edges on the dev database: p10 0.60,
median 0.66, p90 0.76, p99 0.85), so the stored `sim` is rescaled from `[sim_lo, sim_hi]` to `[0, 1]` and
`raw_sim` keeps the cosine. Curated edges (`source='curated'`): a career signal → its career (weight 1), and a
skill → each goal requiring it, weighted `essential`/`optional` and divided by √(number of goals requiring that
skill), so a skill every goal lists does not pull every goal in. `kb.concept_lexeme` holds each word's document
frequency.

### 3.2 Matching (`kb.concept_match(q, kinds, ...)`)

1. **Anchors.** Filler words ("I really love ...", config `query_filler`) are dropped first. For each concept
   sharing a word with the query:
   `q_cov` = IDF mass of the query words it contains / IDF mass of all query words;
   `l_cov` = IDF mass of its label words found in the query / IDF mass of its label words;
   `a = q_cov × (0.6 + 0.4 × l_cov)`. An alias phrase found in the query scores 0.95. A label sharing no word
   with the query can still anchor through whole-word trigram similarity (typos). Labels made only of stopwords
   never anchor. Scores stay absolute, so a query whose specific words match nothing ("automobile") stays weak and
   the flow asks a clarifying question instead of guessing.
2. **Expansion.** For each anchor, its neighbours of the requested kinds. Score of a target =
   `max(a × sim) + hit_bonus × (other anchors that also reach it)`. An anchor that is itself of a requested kind
   counts with sim 1.
3. **Why.** Each result carries the anchors that reached it, so the UI can say "matched *Finance or investing
   club …* → *Asset management analyst*".

All of it is one SQL statement (JIT off: compiling the plan cost ~1.2 s per call against ~0.1 s of execution).
A Python wrapper (`onboarding/similarity.py`) only passes the thresholds from config. `python -m onboarding match
"<text>"` and `GET /onboarding/similarity?q=` show what it returns.

Spot checks on the dev database (`ollama/nomic-embed-text` vectors): "quant trading" → Quantitative trading track
0.88; "data scientist" → Data science intern / Data Science goal; "civil services" → Civil services pathway, UPSC
goal; "I like drawing and designing apps" → UX research / interaction designer; "I want to become a doctor" →
Medical training pathway 0.68, next 0.16; finance club + puzzles + chess → asset management, operations research,
investment banking. Known misses: "machne lerning" (two typos) finds nothing; "automobile engineer" has no
automobile concept in the KB and stays below the confidence bar (0.29).

## 4. Documents

Uploads are processed only with consent. The raw file is **not stored**: we keep its SHA-256, size, kind and
the structured, redacted extraction. Synthetic students only (CLAUDE.md section 2): names, roll numbers,
emails, phone numbers and URLs are discarded before anything is stored, and the stored extraction carries
counts of what was dropped.

**Gradesheet** (`gradesheet.py`): PDF (text layer), TXT, CSV, or manual rows. Scanned images have no text
layer and no OCR runs offline: the student is asked to type the rows. The parser finds term headers
(`2023-24 / I`, `Semester 3`, `Odd 2024` → `YYYY-ODD|EVEN`), course rows (code, optional title, credits,
grade), CPI and SPI. Codes are checked against `kb.catalogue_course`; unknown codes are kept as
`pending_reference`, never dropped and never guessed. Status follows the configured grade scale:
fail grades → backlog, in-progress tokens → current, missing grade → `null` (not a failure, spec 7).

**Resume** (`resume.py`): PDF, DOCX (read with the standard library), TXT or MD. Headings split it into
education, projects, experience / internships, positions of responsibility, skills, achievements and
activities. Each item keeps its text, dates, whether an output link was present, the skills it mentions
(`kb.concept_mentions`) and, for PORs and activities, the closest career signals. Every resume claim is
`self_declared` (spec 9): we cannot inspect a linked output offline.

The student always sees the extracted summary and confirms or corrects it before it counts.

## 5. Goals

**Resolution.** Free text → `concept_match(kinds = goal, track, career)`. A career result is lifted to
its goals through the neighbour graph. Confident when the best score ≥ `resolve.min_score` and leads the
next by `resolve.margin`. Otherwise the student sees up to three candidates plus Other (spec 6). Two
unsuccessful rounds → direct choice from the catalogue list, a custom goal, or exploration. The original
text is always kept.

**Advantages and disadvantages** (`goals.py`), all computed and labelled:

- interest fit: similarity of the goal to the student's interests and activities;
- skill fit: share of the goal's weight already covered by backed or self-declared evidence;
- essential gaps: essential skills with no evidence;
- time: study hours to close the gaps (topic `study_hours` × what is still missing) against committed hours up to the
  target window;
- content: whether our catalogue has study content for the goal (from the recommender's own coverage report);
- placement insights: up to two `kb.v_track_insight` sentences, quoted by id, when the goal is a track.

None of these is a probability of success; the report says so.

## 6. Evidence, priors and the handoff

**Requirement model.** From the goal profile: each requirement is a leaf with a provisional weight
`essential_weight` or `optional_weight` × `target_level`, normalised so the active weights sum to 1
(weight set `onboarding.provisional.v1`, labelled provisional, spec 5). Gates: none are invented; academic
gates come later from the rulebook.

**Evidence labels** (spec 9): `unknown`, `self_declared`, `backed`, `verified`.

| Source | Label | Score |
|---|---|---|
| Course grade, course mapped to the skill (`kb.v_course_skill`) | backed | configured grade → score map × course–skill weight share (provisional) |
| Resume project / internship / skill line | self_declared | `null` |
| POR / activity | self_declared (non-technical branches) | `null` |
| Self-confidence 0 / 0.5 / 1 | self_declared | `null`; kept as `self_confidence`, never turned into a score |
| Validated bank item answered in the diagnostic | backed (verified only if the config allows) | from the item result |

**Readiness** (spec 12): `attainment_i = min(score_i / tau_i, 1)`; `R_lower`, `U`, `R_upper`. Status stays
`provisional` unless the evidence coverage passes the configured bar.

**Diagnostic selection** (spec 10): reserve slots for essential skills with no evidence, then fill by
`D_k = w_k × (1 − self_confidence_k)`, up to 5 skills and 10 questions in total.

**Priors written to the engines.** Grades are written as course records; the assessment engine already turns
them into per-skill priors (`assessment_agent/profile.py`), so onboarding does not count them twice. For
self-declared skills, the recommender's mastery gets a small pooled prior:
`p = (n0 × default + n_sr × self_confidence) / (n0 + n_sr)` with the self-report weight kept low
(config), and `has_theory` / `has_practice` stay false. An existing mastery entry is never overwritten.

**Commit** goes through the recommender store interface (`PgStore.save_profile`, `save_goals`,
`save_preferences`, `save_mastery`), never through another engine's tables, in one call per part with an
idempotency key per session. Each write adds an audit row and an event (`profile.changed`, `goal.changed`,
`preferences.changed`, `evidence.recorded`) to `onboarding.event`, for the bus to pick up.

**Handoff** is the spec's `assess.v1` document, stored as a versioned `onboarding.report` row and passed to the
orchestrator's Personalize step at commit (`Orchestrator.ingest_onboarding`, decision D39):
- the confirmed answers become ACTIVE persona entries with provenance `ONBOARDING`;
- inputs nothing can fill by command become OPEN_QUESTION entries;
- a "short check?" card is raised when the diagnostic did not run, and its "yes" books `ASSESS.schedule`;
- the first plan is built.

A failed handoff stays pending and the scheduler retries it.

## 7. Storage (`backend/migrations/0015_onboarding.sql`)

| Table | What |
|---|---|
| `onboarding.session` | one per onboarding run: student, status, current step, consent, the `assess.v1` state |
| `onboarding.answer` | one row per answer; an edit sets `invalid_at` and inserts a new row |
| `onboarding.upload` | hash, kind, size, status, redacted extraction (no raw file, no raw text) |
| `onboarding.evidence_claim` | every evidence record with label, score, self-confidence, source |
| `onboarding.audit`, `onboarding.event` | audit rows and outgoing domain events |
| `kb.concept`, `kb.concept_neighbor`, `kb.concept_lexeme` | derived similarity index (section 3); dropped by `make reset`, rebuilt by `make onboarding-index` after the embed targets |

## 8. Code map

| File | Job |
|---|---|
| `flow.yaml` | the question bank and step order (radio / checkbox / text / scale / upload, Other / None / Not sure) |
| `models.py` | Pydantic contracts: Question, Option, Answer, Session, extractions, EvidenceClaim, Handoff |
| `config.py` | `config/thresholds.yaml` → `onboarding:` section |
| `questions.py` | renders a question: static options from `flow.yaml`, dynamic ones from the KB |
| `flow.py` | the state machine: next question, answer handling, branch rules |
| `similarity.py` | index build and the `concept_match` / `concept_mentions` wrappers |
| `documents.py` | text extraction and redaction |
| `gradesheet.py`, `resume.py` | parsers |
| `goals.py` | goal resolution, suggestions, advantages / disadvantages |
| `assess.py` | requirement model, evidence merge, readiness, diagnostic selection and runner |
| `store.py` | the `onboarding` schema |
| `commit.py` | writes to the student record through `PgStore` |
| `service.py` | `OnboardingService`: the one API the HTTP layer and CLI use |
| `api.py` | FastAPI router, no frontend yet. Mounted by the orchestrator API at `/api/onboarding/...` (service key when auth is on, since the student id does not exist yet; `ORCH_ONBOARDING=0` turns it off); standalone at `/onboarding/...` via `python -m onboarding serve` |
| `__main__.py` | `python -m onboarding index | chat | serve` |

## 9. Departures from the skill file

- No LLM anywhere (user constraint). Goal clarification uses templates; no live item generation; resource
  reviews are not run (we cannot open URLs). These are reported in `missing_inputs` / `verification_needs`.
- Subtopic confidence (spec 9) is asked per skill, not per subtopic, until the requirement model has
  assessable leaves below skills for every goal.
- The "preferred income" and "desired company" answers are stored as preferences; they are not gates.
