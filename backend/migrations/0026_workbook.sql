-- 0026: the student's workbook: notes and folders, flashcards, study sessions and assignments.
-- Per-student data (CLAUDE.md section 3, D34): every row belongs to one student (student.student). Written only by
-- the workbook service (workbook/service.py, behind the Agent Gateway); the web app never writes these tables.
--
--   student.note_folder     a folder of notes
--   student.note            one note (title, text, optional course), with history
--   student.flashcard_review spaced-repetition state of one card (decks and cards: 0020's flashcard tables)
--   student.study_session   one stretch of study (a timer run, a logged session, or a calendar study block done)
--   student.assignment      an assignment or a quiz the agent or the student added, with its status and history
--   student.workbook_audit  one row per write: actor, command, entity, diff, outcome; the idempotency key is unique
--
-- Facts keep history (<table>_history, admin.enable_history): an update or delete copies the old row first, and a
-- removal sets invalid_at (soft delete). `make reset` restores the pinned snapshot and applies this migration on
-- top, so every row here is gone after a reset. Additive only.

CREATE TABLE student.note_folder (
    folder_id   text PRIMARY KEY CHECK (folder_id ~ '^[A-Za-z0-9_.:-]{1,80}$'),
    student_id  text NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    name        text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
    color       text NOT NULL DEFAULT '',
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    origin text NOT NULL DEFAULT 'student', source_type text NOT NULL DEFAULT 'synthetic',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);
CREATE INDEX note_folder_student ON student.note_folder (student_id) WHERE invalid_at IS NULL;

CREATE TABLE student.note (
    note_id     text PRIMARY KEY CHECK (note_id ~ '^[A-Za-z0-9_.:-]{1,80}$'),
    student_id  text NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    folder_id   text REFERENCES student.note_folder ON UPDATE CASCADE,
    title       text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    body        text NOT NULL DEFAULT '' CHECK (length(body) <= 100000),
    course_code text,                                  -- kb course, by natural key (no FK: a re-ingest must not block)
    tags        jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(tags) = 'array'),
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    origin text NOT NULL DEFAULT 'student', source_type text NOT NULL DEFAULT 'synthetic',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);
CREATE INDEX note_student ON student.note (student_id, updated_at DESC) WHERE invalid_at IS NULL;

-- Flashcards reuse 0020's student.flashcard_deck / student.flashcard (the Flashcard Engine's tables). A note's
-- cards are a deck with extra.note_id; hand-made cards live in decks with model 'manual'. Review state is new:
CREATE TABLE student.flashcard_review (
    deck_id     text NOT NULL,
    card_id     text NOT NULL,
    student_id  text NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    -- spaced repetition (SM-2), computed by code on each review
    ease        double precision NOT NULL DEFAULT 2.5 CHECK (ease >= 1.3),
    interval_days integer NOT NULL DEFAULT 0 CHECK (interval_days >= 0),
    reps        integer NOT NULL DEFAULT 0 CHECK (reps >= 0),
    due_at      timestamptz NOT NULL DEFAULT now(),
    last_reviewed_at timestamptz,
    last_grade  integer CHECK (last_grade IS NULL OR last_grade BETWEEN 0 AND 5),
    origin text NOT NULL DEFAULT 'student',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (deck_id, card_id),
    FOREIGN KEY (deck_id, card_id) REFERENCES student.flashcard (deck_id, card_id) ON UPDATE CASCADE
);
CREATE INDEX flashcard_review_due ON student.flashcard_review (student_id, due_at) WHERE invalid_at IS NULL;

CREATE TABLE student.study_session (
    session_id  text PRIMARY KEY CHECK (session_id ~ '^[A-Za-z0-9_.:-]{1,80}$'),
    student_id  text NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('timer', 'manual', 'calendar')),
    started_at  timestamptz NOT NULL,
    ended_at    timestamptz,                           -- null while a timer runs
    minutes     double precision CHECK (minutes IS NULL OR minutes BETWEEN 0 AND 1440),
    course_code text,
    skill_id    text,
    topic       text NOT NULL DEFAULT '',
    note        text NOT NULL DEFAULT '' CHECK (length(note) <= 2000),
    source_ref  text,                                  -- e.g. the calendar event id of a study block marked done
    CHECK ((ended_at IS NULL) = (minutes IS NULL)),
    CHECK (ended_at IS NULL OR ended_at >= started_at),
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now(),
    origin text NOT NULL DEFAULT 'student', source_type text NOT NULL DEFAULT 'synthetic',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);
CREATE INDEX study_session_student ON student.study_session (student_id, started_at DESC) WHERE invalid_at IS NULL;
-- one running timer per student
CREATE UNIQUE INDEX study_session_one_running ON student.study_session (student_id)
    WHERE ended_at IS NULL AND invalid_at IS NULL;
-- a calendar block is counted once
CREATE UNIQUE INDEX study_session_source ON student.study_session (student_id, source_ref)
    WHERE source_ref IS NOT NULL AND invalid_at IS NULL;

CREATE TABLE student.assignment (
    assignment_id text PRIMARY KEY CHECK (assignment_id ~ '^[A-Za-z0-9_.:-]{1,80}$'),
    student_id  text NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('assignment', 'quiz')),
    title       text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    course_code text,
    skill_id    text,
    status      text NOT NULL DEFAULT 'todo' CHECK (status IN ('todo', 'in_progress', 'submitted', 'graded', 'cancelled')),
    due_at      timestamptz,
    created_by  text NOT NULL DEFAULT 'student' CHECK (created_by IN ('student', 'agent', 'admin')),
    quiz_format text CHECK (quiz_format IS NULL OR quiz_format IN ('mixed', 'mcq', 'numeric', 'code')),
    quiz_session_id text,                              -- assessment.session, once the quiz is started
    score       double precision CHECK (score IS NULL OR score BETWEEN 0 AND 1),
    description text NOT NULL DEFAULT '' CHECK (length(description) <= 4000),
    deliverables jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(deliverables) = 'array'),
    completed_at timestamptz,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    origin text NOT NULL DEFAULT 'student', source_type text NOT NULL DEFAULT 'synthetic',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);
CREATE INDEX assignment_student ON student.assignment (student_id, due_at) WHERE invalid_at IS NULL;

CREATE TABLE student.workbook_audit (
    seq         bigserial PRIMARY KEY,
    audit_id    text NOT NULL UNIQUE,
    idem_key    text UNIQUE,                           -- a retried write returns the first result
    student_id  text NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    actor       text NOT NULL CHECK (actor IN ('student', 'agent', 'admin', 'system')),
    command     text NOT NULL,
    entity      text NOT NULL,
    entity_id   text NOT NULL,
    diff        jsonb NOT NULL DEFAULT '{}'::jsonb,
    outcome     text NOT NULL,
    result      jsonb NOT NULL DEFAULT '{}'::jsonb,
    at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX workbook_audit_student ON student.workbook_audit (student_id, seq DESC);

SELECT admin.enable_history('student', t)
FROM unnest(ARRAY['note_folder', 'note', 'flashcard_review', 'study_session', 'assignment']) AS t;
