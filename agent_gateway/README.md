# Agent Gateway

The **assessment agent**, the **recommendation system** and the **calendar object** as one API for orchestrating agents
(the conversation agent, a planner agent, or any LLM with function calling). Every capability is a
**tool**: listed with its JSON schema, callable through one execute endpoint, and also exposed as a
REST resource with identical validation, errors and audit logging.

```bash
pip install -r requirements.txt
python -m agent_gateway --port 8100          # OpenAPI docs at http://127.0.0.1:8100/docs
```

## For a calling agent

```text
GET  /api/agent/tools?format=openai|anthropic|mcp|generic[&prefix=assessment.]
POST /api/agent/execute   {"tool": "assessment.start_session", "arguments": {...}}
```

- `format=openai` / `anthropic` / `mcp` give schemas ready to pass to that API's `tools` parameter.
  Function names use `__` instead of `.` (`assessment__start_session`); execute accepts either form.
- Every response is one envelope: `{"ok": true, "tool", "result"}` or `{"ok": false, "tool", "error", "message"}`.
- Send `X-Agent-Name: <your agent>`: it is written to the audit log (`AGENT_AUDIT_LOG`, JSONL; argument
  keys only, never values).
- `generic` format also flags each tool `mutates` (writes state) and `slow` (LLM / background job).

| Error | HTTP | Meaning / what to do |
|---|---|---|
| `INVALID_ARGUMENTS`, `INVALID_REQUEST`, `UNKNOWN_ID` | 400 | Fix the arguments; the message names the field |
| `NOT_FOUND`, `UNKNOWN_TOOL` | 404 | Wrong id / tool name |
| `ALREADY_EXISTS`, `NOT_SERVED`, `SESSION_CLOSED`, `ITEM_NOT_SERVABLE` | 409 | Wrong state: e.g. call `next_item` before `submit_attempt` |
| `GOAL_SWITCH_REJECTED`, `GRADING_ERROR` | 422 | Request understood but refused (bad goal template, ungradeable submission) |
| `LOCK_VIOLATION`, `POLICY_FORBIDDEN` | 403 | Calendar: the event's lock or the caller's policy forbids the change |
| `VERSION_MISMATCH`, `OVERLAP` | 409 | Calendar: re-read the event (optimistic locking) or pick another time |
| `LLM_NOT_CONFIGURED` | 503 | Server has no model / key for generation or judging |
| `UNAUTHORIZED` | 401 | Missing or wrong API key |

## Tools

**Assessment** (`assessment.*`, deterministic unless marked)
| Tool | What it does |
|---|---|
| `capabilities` | Skills, formats, assessment types (Bloom range, length, time budget, serving rule), courses, LLM status |
| `get_course` | Syllabus topics, credits, prerequisite, references of a course |
| `register_student` | Survey form fields -> pooled per-skill priors, engine state |
| `get_student`, `get_signals` | Priors and gaps; mastery signals (BKT, Elo, Bloom bands, calibration, fluency, wheel-spin, recall) |
| `build_blueprint` | Decide what to test (gap-driven or explicit cells); engine assigns one syllabus topic per slot |
| `generate_items` *(LLM, background)* | Write + validate questions for the slots; returns `job_id` |
| `get_job` | Job progress and the validated / rejected item ids |
| `list_items`, `get_item` | Bank lookup; `get_item` defaults to the **student view** (no keys) |
| `start_session` | adaptive (warm-up CAT) / until_gate (practice) / fixed (checkpoint); expected score +/- margin |
| `next_item` | Next item (student view) and its predicted accuracy, or `done` with the stop reason |
| `submit_attempt` | Grade the answer, update every signal, return feedback and whether to continue |
| `finish_session`, `get_session` | Result (actual vs expected, learning gain, layer errors, readiness); full audit record |
| `grade_open_answer` *(LLM)* | Stateless judge of an open answer against the rubric |

**Recommendation** (`recommendation.*`)
| Tool | What it does |
|---|---|
| `catalogue` | Goals, skills, courses, or which replan stages each event reruns |
| `replan` | Plan for an event (`initial`, `evidence.recorded`, `goal.changed`, ...); `dry_run` previews |
| `get_plan`, `list_plans`, `explain_item`, `get_gaps` | Read the plan, its versions, why an item is in it, the skill gaps |
| `switch_goal`, `record_evidence`, `update_preferences` | Validated writes that replan in the same call |

**Calendar** (`calendar.*`)
| Tool | What it does |
|---|---|
| `query`, `free_slots`, `conflicts` | The calendar's own Section 5.4 read tools (unchanged schemas) |
| `create_event`, `update_event`, `cancel_event`, `propose_changes` | Its write tools: lock rules (HARD / SOFT / FLEXIBLE), optimistic `expected_version`, dry-run proposals |
| `load_curve`, `deadline_horizon`, `history`, `audit_missed` | Weekly goal-hours factor, upcoming HARD events with prep windows, bi-temporal history, missed-block audit |
| `planning_context`, `sync_study_plan`, `user_edit`, `agent_ask` | Dedicated Calendar Agent broker (policy-checked per `caller` role) |
| `agent_capabilities`, `list_policies`, `agent_audit_log` | Broker discovery; policies are **read-only** here (no self-granted permissions) |

**Bridges**: `bridge.plan_to_calendar` writes the recommender's 2-week plan into the calendar as STUDY_BLOCKs
through `SYNC_STUDY_PLAN` (student-pinned blocks preserved, HARD conflicts checked, older planner blocks
superseded; event ids `evt_study_<rec_id>_v<version>` so the recommender can trace edits back).
`bridge.assessment_to_recommendation` maps tested assessment evidence to the recommender's
skills (`SKILL_MAP` + ChE `COURSE_MAP` in `bridge.py`) and replans with `evidence.recorded`. Idempotent
per session; `dry_run` shows the payload. It sends p_mastery only for skills with >= `min_attempts`
engaged attempts and never overwrites `level_estimate` unless `update_levels=true`.

## Typical flows

**Warm-up diagnostic when a module opens**
1. `assessment.build_blueprint {student_id, assessment_type: "warmup", cells: [...]}` -> slots
2. `assessment.generate_items {student_id, slots}` -> `job_id`; poll `assessment.get_job` until `done`
3. `assessment.start_session {student_id, assessment_type: "warmup", item_ids: validated_item_ids}`
4. loop: `next_item` -> show `item` to the student -> `submit_attempt {submission}` until `next` is `finish_session`
5. `assessment.finish_session` -> `bridge.assessment_to_recommendation` -> the plan adapts ->
   `bridge.plan_to_calendar` -> the student's calendar shows the new study blocks

**Submission shapes** (`submit_attempt.submission`): always `response_time_s` (or `t_shown` +
`t_submitted`), `confidence` 1-3, `hints_requested`; plus `option_chosen` (MCQ), `answer_value` (numeric),
`stage_answers` (staged), `code` or `test_results` (code), `answer_raw` + `scratchpad` (open answers).

## Boundaries the caller must respect

- **Keys never reach students**: show only `next_item.item` / `get_item` (student view). `include_key=true`
  is for reviewers and agents.
- **The LLM never scores**: keyed formats are graded deterministically; open answers by the judge
  (`assessment_agent/skills/llm-judge/SKILL.md`), whose passes count only with a verbatim quote.
- **Student consent is asserted by the caller**: `calendar.user_edit` and `student_requested=true` on the
  calendar write tools grant owner privileges (they can move SOFT / HARD events). Only send them when the
  student explicitly asked for that change.
- **Untrusted code**: server-side code grading is off unless `ASSESS_ENABLE_CODE_EXEC=1` (isolated
  subprocess with a timeout, but not a full sandbox). Otherwise run the item's unit tests in your own
  sandbox and send `test_results`.

## Configuration

| Variable | Purpose |
|---|---|
| `LLM_MODELS`, `LLM_API_KEYS` | Generator model chain and key pool (LiteLLM model strings) |
| `LLM_VALIDATOR_MODELS`, `LLM_VALIDATOR_API_KEYS` | Optional separate chain for validation + judging |
| `AGENT_API_KEY` | Require `Authorization: Bearer <key>` or `X-API-Key` (health and docs stay open) |
| `AGENT_AUDIT_LOG` | JSONL call log path |
| `ASSESSMENT_DATA_DIR`, `RECOMMENDATION_DATA_DIR` | JSON stores (defaults: `assessment_agent/data`, `recommendation_system/data` for the KB) |
| `RECOMMENDATION_STUDENTS_DIR`, `CALENDAR_STUDENTS_DIR` | Per-student files (defaults: `data/student_state/samples/recommendation` and `.../calendar`; with an explicit data dir, `<dir>/students`) |
| `ASSESS_ENABLE_CODE_EXEC` | `1` to grade code answers on the server |
| `CALENDAR_DATA_DIR` | Calendar seeds (default `calander object/data`, shared with its own server) |
| `AGENT_ENABLE_CALENDAR` | `0` to serve without the calendar tools |

Tests: `python -m pytest agent_gateway/tests` (offline: fake LLM, temp data).
