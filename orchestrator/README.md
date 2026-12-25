# Polaris orchestrator: Dialogue Manager, kernel, Personalization Agent

Polaris separates the [chat service](../chat_agent/README.md) from student memory, onboarding and scheduled work. The orchestrator coordinates engine access through the [gateway](../agent_gateway/README.md). See the [personalization guide](personalization/README.md) for learner state.

```bash
python -m orchestrator serve --port 8200        # API (OpenAPI docs at /docs)
python -m chat_agent --port 8250         # separate chat service
python -m pytest orchestrator/tests       # requires test fixtures and an isolated database
```

## Tests and results

The `RESULT_FILES` mapping in [conftest.py](tests/conftest.py) selects which modules emit JSON summaries in `test_results/`. Git ignores those local outputs. The mapping also retains historical entries for suites absent from `main`. See [invariants.py](tests/invariants.py) for shared checks.

| Report | Current module |
| --- | --- |
| 02 | [test_llm_path](tests/test_llm_path.py) |
| 03 | [test_memory_and_debate](tests/test_memory_and_debate.py) |
| 04 | [test_guardrails_and_api](tests/test_guardrails_and_api.py) |
| 17 | [test_engine_integration](tests/test_engine_integration.py) |
| 18 | [test_memory_personalization](tests/test_memory_personalization.py) |
| 19 | [test_personalization_downstream](tests/test_personalization_downstream.py) |
| 20 | [test_resolve](tests/test_resolve.py) |
| 22 | [test_reason_facts](tests/test_reason_facts.py) |
| 23 | [test_retrieval_eval](tests/test_retrieval_eval.py) |

## Service boundaries

The API host is `api/app.py`. Typed contracts live in `contracts/`, orchestration and scheduling in `kernel/`, and engine adapters in `engines/`. Separate retrieval, memory and personalization packages manage grounded answers, episodes and profile updates. The LLM client renders versioned prompts in `llm/prompts/`. Agent skills and subagent definitions live in the chat package.

## API

Use port 8200 for these routes. Student paths below are relative to `/api/students/{sid}/`. Consult the local OpenAPI schema at `/docs` for payloads and mounted onboarding routes.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/health` | Service and model status |
| GET | `memory`, `memory/search`, `memory/export` | Inspect student-scoped facts |
| POST | `memory/learn`, `memory/action` | Submit or review memory changes |
| POST | `sessions/{ses}/close`, `nightly` | Close episodes or run maintenance |
| GET | `audit`, `events` | Inspect changes with service authorization |
| POST | `/api/scheduler/tick` | Execute due scheduled intents |

## Planning decisions

- **Pins.** `PLAN.pin_course` checks offering term, prerequisites (completed + current + earlier plan terms), credit
  cap, timetable slot and the UG rulebook, stores the pin, and pushes all pins to the recommender
  (`recommendation.set_pins`). The semester solver places each pin as a hard choice. Pins it cannot hold come back
  as `unplaced_pins` with a reason, and the student is told.
- **Dry runs** for goals, priorities and preferences run the real recommender on a temporary copy of the
  student's files, so the card shows the diff the real run will produce.
- **Assessment booking and cadence.** The assessment engine has no booking API: `ASSESS.schedule` books a
  FLEXIBLE `ASSESSMENT` event through the calendar tools, and cadence lives in `assessment_settings`.
- **Free slots** are computed here from the study windows, because `calendar.free_slots` counts the all-day
  semester event as busy.
- **Pre-registration and add/drop dates** come from the ingested academic calendar
  (`data/kb/calendar/academic_calendar.json`). Pre-registration for a term is the one held in the term before it.
  Terms the calendar does not cover yet fall back to estimates (`source` says which).
- **D4 vs D7.** D4 settles a conflict outright when the proposal outranks the entry, or a truth source (HARD rule,
  tested evidence) contradicts it. A lower-ranked proposal against a student statement falls to deadlock and D7
  asks the student, which is what flow D (10.4) shows.
- **D4a** reads the current turn's affect with a small lexicon in code, because the extractor runs after the reply.
- **Open decisions kept at the plan's current design.** Direct T3 commands apply with an undo chip. The
  budget is 3 per session and 5 per week. Affect tracking is on by default and can be switched off in the panel.
- **ESC201** (the plan's example) is not in this repo's ChE KB. The buddy says it can't find it instead of guessing.
  The tests use CHE326.

## Configuration

`LLM_MODEL`, `LLM_API_KEY`, `LLM_API_BASE`, `EMBEDDING_MODEL` (as for the other agents), plus:

| Variable | Default | Purpose |
|---|---|---|
| `ORCH_DATA_DIR` | `orchestrator/data` | persona, semantic, episodic memory, turns, state, audit (gitignored) |
| `ORCH_API_KEY` | unset | service key (`Authorization: Bearer` or `X-API-Key`): full access; required for nightly, tick, audit and events |
| `ORCH_STUDENT_KEYS` | unset | `S1024=key1,S2001=key2`: a student key may act only for its own student id. With neither key set the API is open (development only; startup warns) |
| `ORCH_ASYNC_AGENT` | `0` | `1` runs the Personalization Agent in a background thread |
| `ORCH_RUN_SCHEDULER` / `ORCH_SCHEDULER_EVERY_S` | `1` / `60` | intent scheduler loop in the server |
| `ORCH_MAX_LLM_CALLS_PER_TURN` | `8` | per-turn LLM budget (9.3) |
| `ORCH_QUESTIONS_PER_SESSION` / `_PER_WEEK` | `3` / `5` | question budget (5.3) |
| `ORCH_LLM_TIMEOUT_S` | `30` | per-call timeout |
| `ORCH_RETRIEVAL` | `0` | `1`: side questions, careers and refusals are answered from fact cards over the Postgres KB views (`orchestrator/retrieval/`; needs `DATABASE_URL` or `RETRIEVAL_DATABASE_URL`, read as role `kb_reader`). Unreachable database or `0`: the previous answers |
| `ORCH_COUNSELLING_TEXT` | generic text | the contact line in the fixed reply to signs of serious distress; set it to your campus service |

## Review findings to preserve

- Keep reads free of writes, scope facts by student and subject, and make confirmation retries idempotent. Check rejected or retracted facts against memory, audit, transcript and episode retention independently. Review session limits across restarts.
- Check slow calls for blocking work and bound history growth. Test both service and student authorization. Use scripted turns and consistent enrolment, calendar and plan samples to avoid assertions about courses already planned.
- Verify that study windows, session limits, format preferences and tested mastery reach the appropriate engine. Review how observed preferences blend with stated preferences, and whether every engine uses the same student identifier.
- Recheck course-skill evidence for S004 and CHE221, topic-derived prerequisites, and graduate or competitive exam deadlines. Preserve source provenance when changing these mappings. Compare routing and latency on representative journeys before switching models. Treat independent Bloom evaluation as a separate validation step.
