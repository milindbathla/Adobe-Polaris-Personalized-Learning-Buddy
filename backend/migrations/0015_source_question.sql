-- 0015: real questions from outside sources, kept as the source gives them (xls/question_bank/SOURCE_QUESTION_SCHEMA.md,
-- decision D34). Loaded by backend/app/ingest/source_questions.py.
--
--   source_question   one row per source question. Each loader owns the rows of its own source_kind and only ever
--                     upserts or invalidates those (scoped by source_kind and dept), so a later source can never be
--                     invalidated by a reload of another. Only 'dept_sheet' (the department question sheets) is
--                     loaded now; 'nptel_assignment' / course_kind 'nptel' and week / lecture_number are reserved so
--                     that source needs no migration.
--
-- course_ref is a natural key into kb.catalogue_course, not a foreign key: a course that is not ingested yet is a
-- pending_reference warning, never a reject (CLAUDE.md 9.1). serve_verbatim is off by default: nothing shows a
-- source question as it is until someone decides it may be. source_url is stored only, never fetched (CLAUDE.md 2).
-- Keeps history. Additive only.

CREATE TABLE kb.source_question (
    question_id       text PRIMARY KEY CHECK (question_id ~ '^[A-Za-z0-9_.:-]+$'),
    source_kind       text NOT NULL CHECK (source_kind IN ('dept_sheet', 'nptel_assignment')),
    source_file       text NOT NULL,
    source_sheet      text,
    source_row        integer CHECK (source_row > 0),

    course_kind       text NOT NULL DEFAULT 'catalogue' CHECK (course_kind IN ('catalogue', 'nptel')),
    course_ref        text NOT NULL DEFAULT '',
    reference_status  text NOT NULL CHECK (reference_status IN ('resolved', 'pending_reference')),
    course_title      text NOT NULL DEFAULT '',
    dept              text NOT NULL DEFAULT '',
    week              integer CHECK (week > 0),
    lecture_number    integer CHECK (lecture_number > 0),
    topic             text NOT NULL DEFAULT '',
    subtopic          text NOT NULL DEFAULT '',
    topic_matched     text NOT NULL DEFAULT '',     -- the syllabus topic of course_ref that topic matched ('' = none)

    question_text     text NOT NULL DEFAULT '',
    text_hash         text,                         -- of the normalised question text, to find duplicates
    question_type     text NOT NULL CHECK (question_type IN ('mcq_single', 'mcq_multi', 'numeric', 'short_text',
                                                             'descriptive', 'code', 'unknown')),
    options           jsonb NOT NULL DEFAULT '[]'::jsonb,
    answer            text NOT NULL DEFAULT '',
    solution          text NOT NULL DEFAULT '',
    difficulty        integer CHECK (difficulty BETWEEN 1 AND 3),
    bloom_level       integer CHECK (bloom_level BETWEEN 1 AND 6),

    content_status    text NOT NULL CHECK (content_status IN ('text', 'link_only', 'incomplete')),
    answer_status     text NOT NULL CHECK (answer_status IN ('given', 'missing', 'verified')),
    serve_verbatim    boolean NOT NULL DEFAULT false,

    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,

    CHECK (content_status <> 'text' OR question_text <> ''),
    CHECK (content_status <> 'link_only' OR source_url IS NOT NULL),
    CHECK (source_kind <> 'nptel_assignment' OR course_kind = 'nptel')
);

CREATE INDEX source_question_course ON kb.source_question (course_kind, course_ref);
CREATE INDEX source_question_kind ON kb.source_question (source_kind);
CREATE INDEX source_question_text_hash ON kb.source_question (text_hash);

SELECT admin.enable_history('kb', 'source_question');

GRANT SELECT ON kb.source_question TO kb_reader;
