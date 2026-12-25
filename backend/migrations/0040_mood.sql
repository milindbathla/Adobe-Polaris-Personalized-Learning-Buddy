-- Mood tracking for the chat agent (chat_agent/mood/, flag MOOD_TRACKING). Removable: drop schema mood cascade.
-- No student words are kept: a report holds the activity label and the feeling label the guard model read, and the
-- turn it came from (the chat log holds the words).
CREATE SCHEMA IF NOT EXISTS mood;

CREATE TABLE IF NOT EXISTS mood.report (
    report_id   bigserial PRIMARY KEY,
    student_id  text NOT NULL REFERENCES student.student (student_id) ON DELETE CASCADE,
    session_id  text NOT NULL,
    turn_id     text NOT NULL,
    activity    text NOT NULL,                     -- "timed mocks": what the student tied the feeling to
    feeling     text NOT NULL,
    provenance  text NOT NULL CHECK (provenance IN ('explicit', 'inferred')),   -- only explicit counts
    at          timestamptz NOT NULL,
    UNIQUE (student_id, turn_id)                   -- a retried turn records once
);
CREATE INDEX IF NOT EXISTS mood_report_student ON mood.report (student_id, at DESC);

-- One optional offer per activity pattern. A decline stays here, so the same pattern is not offered again.
CREATE TABLE IF NOT EXISTS mood.offer (
    offer_id    text PRIMARY KEY,
    student_id  text NOT NULL REFERENCES student.student (student_id) ON DELETE CASCADE,
    activity    text NOT NULL,
    status      text NOT NULL CHECK (status IN ('proposed', 'accepted', 'declined', 'expired')),
    created_at  timestamptz NOT NULL,
    decided_at  timestamptz,
    expires_at  timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS mood_offer_student ON mood.offer (student_id, activity);
