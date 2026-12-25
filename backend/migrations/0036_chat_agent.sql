-- Chat agent log (D119, chat_agent_plan.md section 6): every chat, every tool call and result, subagent runs, and
-- the cards that carry each write. Rows are added or move status forward; the only delete is "forget my chats".
CREATE SCHEMA IF NOT EXISTS chat;

CREATE TABLE IF NOT EXISTS chat.session (
    session_id  text PRIMARY KEY,
    student_id  text NOT NULL REFERENCES student.student (student_id),
    started_at  timestamptz NOT NULL,
    last_at     timestamptz NOT NULL,
    summary     text                              -- written when the student starts a newer session
);
CREATE INDEX IF NOT EXISTS chat_session_student ON chat.session (student_id, last_at DESC);

CREATE TABLE IF NOT EXISTS chat.message (
    message_id  text PRIMARY KEY,
    session_id  text NOT NULL REFERENCES chat.session (session_id),
    student_id  text NOT NULL REFERENCES student.student (student_id),
    seq         integer NOT NULL,
    role        text NOT NULL CHECK (role IN ('student', 'assistant', 'tool', 'system')),
    agent_id    text,                             -- null = the main agent; else a subagent's transcript
    turn_id     text,
    text        text NOT NULL DEFAULT '',
    tool_name   text,
    tool_args   jsonb,
    tool_ok     boolean,
    tool_result jsonb,
    at          timestamptz NOT NULL,
    tsv         tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(text, ''))) STORED,
    UNIQUE (session_id, seq)
);
CREATE INDEX IF NOT EXISTS chat_message_student_at ON chat.message (student_id, at DESC);
CREATE INDEX IF NOT EXISTS chat_message_tsv ON chat.message USING gin (tsv);

CREATE TABLE IF NOT EXISTS chat.agent_run (
    agent_id    text PRIMARY KEY,
    session_id  text NOT NULL REFERENCES chat.session (session_id),
    student_id  text NOT NULL REFERENCES student.student (student_id),
    type        text NOT NULL,
    task        text NOT NULL DEFAULT '',
    inputs      jsonb NOT NULL DEFAULT '{}',
    background  boolean NOT NULL DEFAULT false,
    status      text NOT NULL CHECK (status IN ('running', 'ok', 'error', 'timeout')),
    result      jsonb,
    delivered   boolean NOT NULL DEFAULT false,   -- a background result is shown once, at the next turn
    started_at  timestamptz NOT NULL,
    finished_at timestamptz
);
CREATE INDEX IF NOT EXISTS chat_agent_run_student ON chat.agent_run (student_id, status);

CREATE TABLE IF NOT EXISTS chat.action (
    action_id     text PRIMARY KEY,
    session_id    text NOT NULL REFERENCES chat.session (session_id),
    student_id    text NOT NULL REFERENCES student.student (student_id),
    agent_id      text,
    kind          text NOT NULL CHECK (kind IN ('CONFIRM', 'UNDO')),
    tool          text NOT NULL,
    args          jsonb NOT NULL DEFAULT '{}',
    target        text NOT NULL,
    title         text NOT NULL,
    summary_lines jsonb NOT NULL DEFAULT '[]',
    status        text NOT NULL CHECK (status IN ('proposed', 'applied', 'declined', 'expired', 'failed', 'undone')),
    before        jsonb,
    preview       jsonb,
    result        jsonb,
    undo_of       text REFERENCES chat.action (action_id),
    created_at    timestamptz NOT NULL,
    decided_at    timestamptz,
    expires_at    timestamptz NOT NULL
);
-- TARGET_BUSY: one open change card per target (plan section 5); store.create_action reads this name
CREATE UNIQUE INDEX IF NOT EXISTS chat_action_one_open_per_target ON chat.action (student_id, target)
    WHERE status = 'proposed' AND kind = 'CONFIRM';
CREATE INDEX IF NOT EXISTS chat_action_student ON chat.action (student_id, status);
