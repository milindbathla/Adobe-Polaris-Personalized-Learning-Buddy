-- Chat turn trace (D141): every model call and every guard, review, grounding and memory step of a turn, tied to the
-- turn by turn_id (the same id chat.message carries). Tool calls stay in chat.message, which gains their duration.
-- No foreign keys: a trace write must never fail a turn.
ALTER TABLE chat.message ADD COLUMN IF NOT EXISTS duration_ms integer;

CREATE TABLE IF NOT EXISTS chat.trace (
    trace_id   bigserial PRIMARY KEY,
    turn_id    text NOT NULL,
    session_id text,
    student_id text NOT NULL,
    agent_id   text,                 -- null = the main agent
    kind       text NOT NULL,        -- model | guard | review | grounding | memory
    name       text NOT NULL,        -- the model for a model call, else the step's name
    purpose    text,                 -- what the model call was for: main, review, guard, summary, subagent ...
    at         timestamptz NOT NULL DEFAULT now(),
    ms         integer,
    ok         boolean NOT NULL DEFAULT true,
    data       jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS chat_trace_turn ON chat.trace (turn_id, at);
CREATE INDEX IF NOT EXISTS chat_trace_student ON chat.trace (student_id, at DESC);
