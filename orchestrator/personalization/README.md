# Personalization agent

The personalization agent does two jobs for the orchestrator. It tells the orchestrator agent how to sound in this
turn (tone), and it keeps what the student told the buddy (memory). It never writes the reply and never changes a
setting, a plan or the calendar. The orchestrator agent does those with its tools.

| File | Job |
|---|---|
| `tone.py` | The guard model's mood labels become one or two fixed sentences in the agent's instructions. Also the mood-tracking switch (`set_tracking`). |
| `memory.py` | `StudentMemory`: mem0 2.2.1 on pgvector (Qdrant on disk with no database), model calls through our LiteLLM client. Read: `search` (hybrid meaning + exact words), `valid`, `all`. Write: `add`, `invalidate`, `restore`, `link_entry`, `wipe`. |
| `agent.py` | `PersonalizationAgent`: writes memory after each turn, plus the nightly fulfilment check, the learner profile and the onboarding handoff. |
| `llm/prompts/sp-pa-extract.md`, `sp-pa-reconcile.md` | The two prompts the memory writer uses. |

## Tone (on the reply path)

1. The guard model reads the turn and returns labels: distress, feeling, language.
2. `tone_note(distress, feeling, language, tracking_on)` picks fixed sentences ("The student sounds anxious. Be warm
   and gentle ...", "They wrote in Hinglish: reply in Hinglish."). No student text goes into the instructions.
3. The note goes into SP-DM-AGENT as `{{tone}}`. Mood changes how the reply sounds, never what the agent does.

Mood tracking off: every turn reads as calm.

## Memory read (on the reply path, sync)

`ContextAssembler` (`dialogue/context.py`) calls `StudentMemory.search(sid, text, k)` for the turn, and the hits go to
the agent inside DATA. mem0 ranks by meaning and by the exact words together, scoped to one student and to facts
still valid (`status = ACTIVE`).

## Memory write (after the reply, async)

The kernel publishes `turn.committed`; `PersonalizationAgent.on_turn` runs in a worker thread.

1. **Skip** a turn the guard refused as an injection.
2. **Extract** (SP-PA-EXTRACT v4, with CURRENT_TERM so a course intent carries its term). The model returns up to five facts. Each has a kind (FACT, PREFERENCE, CONSTRAINT,
   INTENT, COMMITMENT), one plain sentence, the exact quote, a subject key and an expiry class. Code checks:
   - the quote is really in the student's message;
   - the subject key has the shape `area:subject`;
   - no contact detail the guard removed.

   A turn that was only a request (the tools already stored what it said) keeps only stated facts and goal aims.
3. **Entry.** `entry_from_fact` turns the fact into a persona entry. Code reads the subject key:
   - `course:<code>` on an INTENT, for a course the catalogue knows: a course intent. It gets the term, a
     registration reminder, and is fulfilled once the student takes the course.
   - `goal:...` on an INTENT: a career aim.
   - The expiry class becomes a date (TODAY, THIS_WEEK, UNTIL_EXAMS_END from the academic calendar, FOR_NOW after
     `right_now_days`). The entry expires then.
4. **Reconcile** with mem0. The nearest stored facts are found.
   - Nothing close (score < 0.60): add.
   - Same words (score >= 0.92): no-op, nothing is submitted.
   - Otherwise SP-PA-RECONCILE says ADD, UPDATE, SUPERSEDE or NOOP.
   - A replaced fact is marked SUPERSEDED, never rewritten.
   - Two facts with different subject keys never replace each other.
5. **Submit** the entry to the kernel as a MemoryPatch, with the entries it replaces: the one behind mem0's target,
   and any live entry of the same kind under the same subject key. This is the only place that decides what a fact
   replaces. The kernel (`_submit_patch`) runs code checks only and applies it:
   - the store's checks: the agent's token, the quote is a verbatim span of that student turn, the write rate, not
     instruction-like text;
   - every ref exists (a course, goal or term in the catalogue);
   - HARD rules: no course intent for a past term, nothing marks a skill mastered, a cap on scheduled reminders.

   If the kernel rejects it, mem0 drops the new fact and restores the one it replaced.

If the model fails, nothing is learnt from that turn, and the next reply says "I couldn't save ... Please tell me
again." There are no retry queues and no rules reading the student's words.

### Subject keys code acts on

| Key | What code does |
|---|---|
| `course:<code>` | course intent (term, registration reminder, fulfilment) |
| `goal:career`, any `goal:...` | a goal change retires these intents |
| `goal:pause` | resuming the goal retires it |
| `pref:<setting field>` | a change to that setting retires it (`hours_per_week`, `preferred_windows`, ...) |

Any other key only links a newer fact on the same subject to the older one.

## Nightly (`Orchestrator.nightly`)

- `fulfilment_check`: a course intent the student took becomes FULFILLED; anything past its date becomes EXPIRED.
- `learner_profile`: code only, from what the engines measured (assessment signals, done vs missed blocks by time of
  day, format weights). The panel shows it under "How you learn".

## Onboarding (`from_onboarding`)

The onboarding report becomes confirmed entries, OPEN_QUESTION entries for what no chat command can fill, and two
possible cards (weekly hours, a diagnostic test). Pure: the kernel writes them.
