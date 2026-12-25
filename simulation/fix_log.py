"""Code fixes made for this simulation. An entry reaches the error registry as Fixed only when the run's own check
named in ``verified_by_check`` passes; otherwise it is recorded as "Fix applied, not verified". Each original error
was observed before the fix (evidence says how), so the registry keeps the error and the recovery separately."""
from __future__ import annotations

FIXES = [
    {
        "component": "orchestrator LLM backend, strict structured output (orchestrator/llm/client.py)",
        "category": "llm",
        "message": "Every pa.respond call (the Personalization Agent answering a critic objection) failed on GPT-4o "
                   "via Velona with 400 'The model could not process this request'; 8 of 8 in "
                   "SIM_20261128_192909, so debated memory proposals never got a response.",
        "evidence": "simulation_runs/SIM_20261128_192909/llm_interactions.jsonl; replaying the same prompt in JSON "
                    "mode succeeds, with the strict json_schema it fails",
        "root_cause": "strict_schema(ProposalResponse) contains a free-form object (ObjectionResponse.revised: dict, "
                      "additionalProperties: true). OpenAI-style strict structured output requires every object to "
                      "list its keys, so the endpoint refuses the whole request. The models tested before (Gemini) "
                      "tolerated it.",
        "severity": "high", "pre_existing": True,
        "fix_applied": "strict_expressible(schema); LiteLLMBackend.complete sends a call whose schema strict mode "
                       "cannot express in JSON mode with the schema stated in the system prompt; the reply is "
                       "validated against the Pydantic model as before. Expressible schemas stay strict.",
        "files": ["orchestrator/llm/client.py"],
        "verified_by_check": "pa.respond calls succeed",
        "verify": "call_ok:pa.respond",
        "tests": "orchestrator/tests/test_strict_schema_fallback.py (3 passed); direct replay of the failed call "
                 "through LiteLLMBackend on Velona validates against ProposalResponse",
    },
    {
        "component": "orchestrator LLM backend (orchestrator/llm/client.py) + environment",
        "category": "llm",
        "message": "37 of 40 orchestrator LLM calls failed with 'tenacity import failed please run pip install "
                   "tenacity'; the real first-attempt error, hidden behind it, was OpenRouter HTTP 402 'This "
                   "request's maximum cost exceeds your available credits'. Every chat turn fell back to an UNSURE "
                   "clarification and the buddy composer, guard, Stage A and personalization extractor never ran.",
        "evidence": "simulation_runs/SIM_20261128_183626/llm_interactions.jsonl (37 errors) and errors ERR-014..; "
                    "replaying the failed prompts with num_retries=0 shows the 402; the same prompt with "
                    "max_tokens=1500 succeeds (3643 prompt / 29 completion tokens)",
        "root_cause": "(1) LiteLLMBackend sends no max_tokens, so OpenRouter reserves GPT-4o's full output window "
                      "(16k tokens) against a small credit balance and refuses; (2) LiteLLM's retry path imports "
                      "tenacity, which is not in requirements.txt, so the retry crashed and masked the 402.",
        "severity": "high", "pre_existing": True,
        "fix_applied": "LiteLLMBackend._kw sends max_tokens from ORCH_LLM_MAX_TOKENS (default 2048, 0 = off; "
                       "documented in .env.example); tenacity>=8,<10 added to requirements.txt and installed in "
                       ".venv; decision D50.",
        "files": ["orchestrator/llm/client.py", "requirements.txt", ".env.example", "docs/DECISIONS.md"],
        "verified_by_check": "orchestrator LLM calls succeed",
        "verify": "llm_ok",
        "tests": "the continuation run's llm_interactions.jsonl (no 402 / tenacity errors)",
    },
    {
        "component": "recommendation_system knowledge graph (recommendation_system/src/graph.py)",
        "category": "knowledge retrieval",
        "message": "GraphIntegrityError: KB integrity problems: topic t_calculus: unknown course MTH102 ... (27 topics). "
                   "RecommendationService could not be built on the Supabase KB at all.",
        "evidence": "simulation_runs/SIM_20261128_183213 (aborted in build_stack; errors/errors.jsonl holds the full "
                    "stack trace)",
        "root_cause": "On Supabase kb.course is empty (engine KB never seeded) but kb.topic still names the placeholder "
                      "engine courses (MTH102, CHE211, CS201, ...). JSONGraphLoader treated a topic's unknown course "
                      "as a hard integrity failure, contrary to CLAUDE.md 9.1 (dangling references are "
                      "pending_reference warnings while data is incomplete).",
        "severity": "high", "pre_existing": True,
        "fix_applied": "graph.py: a topic whose course is not in the engine KB is recorded in "
                       "KnowledgeGraph.pending_references and no longer raises; prerequisite, skill, cycle and "
                       "content checks stay strict. courses_teaching() already ignored unknown courses.",
        "files": ["recommendation_system/src/graph.py"],
        "verified_by_check": "recommender knowledge graph builds on the Supabase KB",
        "tests": "recommendation_system/tests/test_pending_topic_course.py",
    },
    {
        "component": "onboarding / course ledger (onboarding/flow.py)",
        "category": "course mapping",
        "message": "A typed course row with no grade from a past term (e.g. 'MTH111 2024-ODD') was stored as a "
                   "CURRENT course (status 'current'), so S1's finished first-year courses would have gone into "
                   "current_courses and been treated as being taken now.",
        "evidence": "pre-fix probe: GS.parse_lines(['MTH111 2024-ODD', ...]) -> status 'current' for every ungraded "
                    "row (session transcript of this task; reproduced by "
                    "onboarding/tests/test_simulation_fixes.py::test_past_ungraded_rows_were_current_before_fix)",
        "root_cause": "gradesheet.parse_lines maps every row without a grade to default_status_no_grade='current'; "
                      "it never compares the row's term with the running term. DESIGN.md section 4 says a missing "
                      "grade is null, not a failure.",
        "severity": "high", "pre_existing": True,
        "fix_applied": "flow._past_ungraded_completed(): after parsing typed rows, an ungraded row whose engine term "
                       "is before the student's current term becomes 'completed' (grade unknown) with a warning. "
                       "Rows of the running term or with no/unknown term keep the parser's reading.",
        "files": ["onboarding/flow.py"],
        "verified_by_check": "onboarding readback: completed_courses_match_BSBE_sem1_4",
        "verify": "past_ungraded_completed",
        "tests": "onboarding/tests/test_simulation_fixes.py",
    },
    {
        "component": "onboarding / student identity (onboarding/service.py, onboarding/api.py)",
        "category": "student profile validation",
        "message": "Onboarding could not create a student under a given synthetic id: start(student_id='S1') "
                   "requires S1 to exist already, and a new student always gets the next S5000+ id, so S1 could "
                   "not be onboarded as S1.",
        "evidence": "onboarding/service.py start(): 'no student {id}; start without a student id to create one'; "
                    "commit.allocate_student_id() allocates S5000+ (failure case 'incorrect student id' in this run "
                    "shows the refusal)",
        "root_cause": "The flow had only two modes (re-onboard an existing id, or allocate a fresh id).",
        "severity": "medium", "pre_existing": True,
        "fix_applied": "start(new_student_id=...) (and the same body field on POST /onboarding/sessions): a "
                       "synthetic S<digits> id that must be free in student.student and in every onboarding "
                       "session; the session carries it and commit() uses it. It can never overwrite a record.",
        "files": ["onboarding/service.py", "onboarding/api.py"],
        "verified_by_check": "onboarding readback: student_id_is_S1",
        "tests": "onboarding/tests/test_simulation_fixes.py",
    },
]
