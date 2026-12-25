# chat_agent: the chat, as skills + subagents over the fixed engines

The chat service runs on port 8250. See [gateway tools](../agent_gateway/README.md) and [orchestration](../orchestrator/README.md).

It replaces the orchestrator's chat only. One model calls the Agent Gateway's tools; the engines are not changed.

## Where things are

| What | File |
|---|---|
| **Skills** (one folder each; front matter = name, description, tools; body = instructions) | `chat_agent/skills/<name>/SKILL.md` |
| **Subagent types** (front matter = name, description, preloaded skills, background) | `chat_agent/agents/<type>.md` |
| System prompt, subagent rules, DATA blocks | `chat_agent/prompts.py` |
| The loop: skills, tool calls, subagents, background results | `chat_agent/agent.py` |
| Writes: preview → card → apply once → Undo | `chat_agent/actions.py` |
| Which tools are writes, card text, the agent's own limits | `chat_agent/catalog.py` |
| Gateway client, server-owned arguments (`student_id`, `now`, `caller`, `student_requested`) | `chat_agent/gateway.py` |
| State card (code reads the engines each turn) | `chat_agent/state_card.py` |
| Reply check, follow-up chips (D135) | `chat_agent/review.py`, `ChatAgent._checked` |
| Chat log (schema `chat`, migration `backend/migrations/0036_chat_agent.sql`) | `chat_agent/store.py` |
| Models (LiteLLM; placeholder = no model) | `chat_agent/llm.py`, `chat_agent/config.py` |
| HTTP API (the website's 3 chat endpoints, health, forget) | `chat_agent/server.py` |
| Tests | `chat_agent/tests/` |

## Skills

| Skill | Engine | Load when the student... | Writes (as cards) |
|---|---|---|---|
| [`plan`](skills/plan/SKILL.md) | recommendation | asks what is in the plan, why, gaps, credits left | none |
| [`plan-change`](skills/plan-change/SKILL.md) | recommendation | wants to lock a course, switch goal, change hours / times / formats / exclusions, record results, rule settings, revert | `set_pins`, `switch_goal`, `add_short_goal`, `update_preferences`, `update_record`, `set_rule_settings`, `record_rule_waiver`, `revert_plan`, `replan` |
| [`academic-rules`](skills/academic-rules/SKILL.md) | recommendation | asks "am I allowed", "can I take X in Y", rule text | none |
| [`quiz`](skills/quiz/SKILL.md) | assessment | says "quiz me", answers a question | quiz steps, no card |
| [`mastery`](skills/mastery/SKILL.md) | assessment | asks how well they know a skill, readiness, past quiz | none |
| [`calendar`](skills/calendar/SKILL.md) | calendar | asks what's on, free time, exams, deadlines | none |
| [`calendar-change`](skills/calendar-change/SKILL.md) | calendar | wants to add, move, mark done, lock, cancel, add an exam | `user_edit`, `add_exam` |
| [`chat-history`](skills/chat-history/SKILL.md) | chat log | asks what was said or changed before | none |

## Subagents

| Type | Skills | For |
|---|---|---|
| [`course-move-checker`](agents/course-move-checker.md) | plan, academic-rules | can 1-3 courses go in given terms; nearest term that works |
| [`week-review`](agents/week-review.md) | calendar, plan, mastery | how the week went, what to change |
| [`goal-explainer`](agents/goal-explainer.md) | plan, mastery | what 1-3 goals need vs where the student is |
| [`history-search`](agents/history-search.md) | chat-history | broad searches of the chat log |

## Run

```bash
docker compose up -d --build          # starts chat_agent with the rest; the website's chat uses it
curl http://127.0.0.1:8250/api/health
.venv/bin/python -m chat_agent --port 8250   # outside Docker (needs DATABASE_URL, AGENT_API_KEY, the gateway)
```

Models: `CHAT_LLM_MODEL`, `CHAT_SUBAGENT_MODEL` (default `placeholder/...` = no model: the chat replies with the
state card and makes no model call; subagents are refused). Set a real LiteLLM model name and `CHAT_LLM_API_KEY`
(or `LLM_API_KEY`) to turn the agent on.

## Tests

```bash
TEST_DATABASE_URL=postgresql://buddy:REPLACE_WITH_LOCAL_PASSWORD@127.0.0.1:5433/postgres .venv/bin/python -m pytest chat_agent/tests -q
```
Fake gateway + scripted model; no model or network call.

## Chat API and mood settings

Use POST `/api/turn` and POST `/api/cards/{card_id}/respond` for a turn and a decision. Student-scoped routes under `/api/students/{sid}/` expose turns, progress, the progress stream and chat deletion. Check the running service's `/docs` for request schemas.

Set `MOOD_TRACKING=0` and restart the chat service to disable mood hooks and omit mood rules from the guard prompt. The learner's `affect_tracking` preference belongs to the orchestrator. The switch preserves existing data and migration 0040. If revisiting the feature, review the guard schema, prompt placeholders, card responses, tool exposure and forget path together. Check `tests/test_mood.py` and the orchestrator guard tests.
