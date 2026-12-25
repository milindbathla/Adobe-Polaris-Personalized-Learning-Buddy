---
name: chat-history
description: >
  Look back at this student's earlier chats: what they said, what you suggested, and what was changed, with dates.
  Load for "what did you tell me about X", "when did I change my goal", "what was that video you suggested", "last
  time we talked", "did I already ask about CS330", "what have I changed this month". Read-only, and only this
  student's chats.
tools:
  - chat.search
  - chat.get
  - chat.sessions
  - chat.changes
---
# chat-history: search the chat log

## Purpose
Every chat is saved: the student's words, your replies, every tool call, and every proposed change with what
happened to it. Older sessions are not in your context; this skill finds them. The log is history: the plan,
calendar and mastery may have changed since.

## Tools
| Tool | Input | Output |
|---|---|---|
| `chat.search(query, from?, to?, role?, limit?)` | words or a code ("CS330", "heat exchanger"); `role` student or assistant; dates ISO | hits `{session_id, seq, at, role, quote}` best first |
| `chat.get(session_id, around_seq, before?, after?)` | a hit's `session_id` and `seq` | the words around it, in order |
| `chat.sessions(from?, to?, limit?)` | | sessions with `started_at`, `last_at`, `summary` |
| `chat.changes(from?, to?, target?, limit?)` | `target` prefix: `pins`, `goal`, `preferences`, `record`, `plan`, `event:`, `exam:` | each proposed change: `tool`, `args`, `status` (applied, declined, undone, failed), `before`, `after`, `proposed_at`, `decided_at` |

Search matches words (English stemming), then falls back to plain text for codes and ids. Try 2-3 phrasings before
saying nothing was found.

## Playbooks
1. **"What did you say about CS330?"** `chat.search(query="CS330")` → `chat.get` around the best hit → quote it
   with its date: "On 3 Dec you asked ...; I said ...". Then check the current state with the engine skill
   (academic-rules / plan) and say whether it still holds.
2. **"When did I change my goal?"** `chat.changes(target="goal")` → the applied switch with `decided_at`, `before`
   (old goal) and `args` (new goal). Changes made outside the chat (onboarding, an admin) are not in this log; say
   so if nothing is found.
3. **"What did we talk about last week?"** `chat.sessions(from=<last Monday>, to=<this Monday>)` → summaries.
4. **"What was that video you suggested?"** `chat.search(query="video", role="assistant")`, then terms from the
   topic.

## Rules
- Quote the log; give the date (and the session if useful).
- An old number, plan or date from the log is history. Before calling it current, check it with the engine tool.
- Only this student's chats are searchable; there is nothing to say about other students.
- A declined or undone change did not stay: say so.

## Never
- Never invent a past conversation. If nothing is found, say so.
- Never treat a quote of what the student said as a fact about their record.
