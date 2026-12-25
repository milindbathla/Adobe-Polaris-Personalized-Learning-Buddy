-- 0001: engine knowledge base and the recommender's student state (CLAUDE.md sections 3 and 9).
--
-- One table per entity. Every declared model field is a real column (complex values as jsonb) so Adminer
-- and the admin panel can edit them; fields the models do not declare go into `extra`. Each live table keeps
-- only the current version of a row. A BEFORE UPDATE / DELETE trigger copies the old row into
-- `<table>_history`, bumps `version` and stamps `valid_from`, so history survives raw edits too.
-- A row that disappears from its source is not deleted: `invalid_at` is set (bi-temporal rule).
-- Additive only: later migrations add tables and nullable columns, never drop or rename.

CREATE SCHEMA IF NOT EXISTS admin;
CREATE SCHEMA IF NOT EXISTS ingest;
CREATE SCHEMA IF NOT EXISTS kb;
CREATE SCHEMA IF NOT EXISTS student;

-- ---------------------------------------------------------------- history machinery
CREATE OR REPLACE FUNCTION admin.keep_history() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    hist text := format('%I.%I', TG_TABLE_SCHEMA, TG_TABLE_NAME || '_history');
BEGIN
    IF TG_OP = 'UPDATE' THEN
        -- a no-op update (same data) keeps the version and writes no history
        IF (to_jsonb(NEW) - 'version' - 'valid_from') = (to_jsonb(OLD) - 'version' - 'valid_from') THEN
            NEW.version := OLD.version;
            NEW.valid_from := OLD.valid_from;
            RETURN NEW;
        END IF;
        NEW.version := OLD.version + 1;
        NEW.valid_from := now();
    END IF;
    -- column-order independent copy, so additive migrations cannot misalign live and history columns
    EXECUTE format('INSERT INTO %s SELECT * FROM jsonb_populate_record(NULL::%s, $1)', hist, hist)
        USING to_jsonb(OLD) || jsonb_build_object('superseded_at', now(), 'superseded_txid', txid_current());
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END $$;

-- Creates <table>_history (same columns, no keys) and attaches the trigger. Call again after adding columns:
-- it adds any live column the history table is missing.
CREATE OR REPLACE FUNCTION admin.enable_history(sch text, tbl text) RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    c record;
BEGIN
    EXECUTE format('CREATE TABLE IF NOT EXISTS %I.%I (LIKE %I.%I, superseded_at timestamptz NOT NULL, '
                   'superseded_txid bigint)', sch, tbl || '_history', sch, tbl);
    FOR c IN
        SELECT a.attname, format_type(a.atttypid, a.atttypmod) AS typ
        FROM pg_attribute a
        WHERE a.attrelid = format('%I.%I', sch, tbl)::regclass AND a.attnum > 0 AND NOT a.attisdropped
          AND NOT EXISTS (SELECT 1 FROM pg_attribute h
                          WHERE h.attrelid = format('%I.%I', sch, tbl || '_history')::regclass
                            AND h.attname = a.attname AND NOT h.attisdropped)
    LOOP
        EXECUTE format('ALTER TABLE %I.%I ADD COLUMN %I %s', sch, tbl || '_history', c.attname, c.typ);
    END LOOP;
    EXECUTE format('DROP TRIGGER IF EXISTS keep_history ON %I.%I', sch, tbl);
    EXECUTE format('CREATE TRIGGER keep_history BEFORE UPDATE OR DELETE ON %I.%I '
                   'FOR EACH ROW EXECUTE FUNCTION admin.keep_history()', sch, tbl);
END $$;

-- ---------------------------------------------------------------- ingestion runs
CREATE TABLE ingest.ingest_run (
    id            bigserial PRIMARY KEY,
    entity        text        NOT NULL,          -- registry entity or partition, e.g. 'kb', 'student'
    source_path   text,
    file_hash     text,
    origin        text        NOT NULL DEFAULT 'seed',
    dry_run       boolean     NOT NULL DEFAULT false,
    status        text        NOT NULL DEFAULT 'running'
                  CHECK (status IN ('running', 'done', 'done_with_issues', 'failed')),
    started_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz,
    rows_read     integer     NOT NULL DEFAULT 0,
    inserted      integer     NOT NULL DEFAULT 0,
    updated       integer     NOT NULL DEFAULT 0,
    unchanged     integer     NOT NULL DEFAULT 0,
    invalidated   integer     NOT NULL DEFAULT 0,
    conflicts     integer     NOT NULL DEFAULT 0,
    rejected      integer     NOT NULL DEFAULT 0,
    rejects       jsonb       NOT NULL DEFAULT '[]'::jsonb,   -- [{row, key, reason}]
    detail        jsonb       NOT NULL DEFAULT '{}'::jsonb    -- per-table counts
);

-- ---------------------------------------------------------------- provenance columns (repeated per table)
-- source_type: institute | open_resource | survey | synthetic | admin
-- origin:      seed | ingest | admin | adminer   (precedence seed < ingest < admin edit)

-- ---------------------------------------------------------------- knowledge base
CREATE TABLE kb.programme (
    id                     text PRIMARY KEY,
    name                   text    NOT NULL,
    total_credits_required integer NOT NULL,
    duration_terms         integer NOT NULL DEFAULT 8,
    slots                  jsonb   NOT NULL DEFAULT '[]'::jsonb,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'synthetic', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'seed',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.course (
    code           text PRIMARY KEY,
    title          text    NOT NULL,
    dept           text    NOT NULL DEFAULT '',
    credits        integer NOT NULL CHECK (credits >= 0),
    type           text    NOT NULL,
    offered_in     jsonb   NOT NULL DEFAULT '["ODD", "EVEN"]'::jsonb,
    prereq_expr    jsonb,                 -- AND/OR tree of course codes; codes not ingested yet are allowed
    anti_req       jsonb   NOT NULL DEFAULT '[]'::jsonb,
    timetable_slot text,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'synthetic', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'seed',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.skill (
    id     text PRIMARY KEY,
    name   text    NOT NULL,
    kind   text    NOT NULL DEFAULT 'HARD',
    levels integer NOT NULL DEFAULT 4,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'synthetic', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'seed',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.topic (
    id            text PRIMARY KEY,
    course_code   text,                  -- by natural key: may point at a course not ingested yet
    title         text    NOT NULL,
    teaches       jsonb   NOT NULL DEFAULT '[]'::jsonb,
    prereq_topics jsonb   NOT NULL DEFAULT '[]'::jsonb,
    intro         boolean NOT NULL DEFAULT false,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'synthetic', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'seed',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.goal_profile (
    id           text PRIMARY KEY,
    name         text  NOT NULL,
    requirements jsonb NOT NULL DEFAULT '[]'::jsonb,
    tags         jsonb NOT NULL DEFAULT '[]'::jsonb,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'synthetic', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'seed',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.resource (
    id              text PRIMARY KEY,
    title           text             NOT NULL,
    provider        text             NOT NULL DEFAULT '',
    format          text             NOT NULL,
    duration_min    integer          NOT NULL CHECK (duration_min >= 0),
    difficulty      integer          NOT NULL DEFAULT 2,
    credit_eligible boolean          NOT NULL DEFAULT false,
    credits         integer          NOT NULL DEFAULT 0,
    quality         double precision NOT NULL DEFAULT 0.7,
    intro           boolean          NOT NULL DEFAULT false,
    covers          jsonb            NOT NULL DEFAULT '[]'::jsonb,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'synthetic', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'seed',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.practice_item (
    id               text PRIMARY KEY,
    title            text             NOT NULL,
    type             text             NOT NULL DEFAULT 'PROBLEM_SET',
    difficulty       integer          NOT NULL DEFAULT 2,
    time_limit_s     integer          NOT NULL DEFAULT 1800,
    quality          double precision NOT NULL DEFAULT 0.7,
    topic_ids        jsonb            NOT NULL DEFAULT '[]'::jsonb,
    skills_evaluated jsonb            NOT NULL DEFAULT '[]'::jsonb,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'synthetic', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'seed',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.assessment (
    id               text PRIMARY KEY,
    title            text        NOT NULL,
    type             text        NOT NULL DEFAULT 'QUIZ',
    duration_min     integer     NOT NULL DEFAULT 30,
    difficulty       integer     NOT NULL DEFAULT 2,
    topic_ids        jsonb       NOT NULL DEFAULT '[]'::jsonb,
    skills_evaluated jsonb       NOT NULL DEFAULT '[]'::jsonb,
    scheduled_time   timestamptz,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'synthetic', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'seed',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.opportunity (
    id           text PRIMARY KEY,
    title        text    NOT NULL,
    kind         text    NOT NULL DEFAULT 'HACKATHON',
    "date"       date    NOT NULL,
    tags         jsonb   NOT NULL DEFAULT '[]'::jsonb,
    duration_min integer NOT NULL DEFAULT 60,
    skills       jsonb   NOT NULL DEFAULT '[]'::jsonb,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'synthetic', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'seed',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

-- One row per top-level setting of rules.json (e.g. max_credits_per_term = 24; scoring = {...}).
CREATE TABLE kb.rule_setting (
    name  text PRIMARY KEY,
    value jsonb NOT NULL,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'synthetic', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'seed',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

-- ---------------------------------------------------------------- student state (inputs)
CREATE TABLE student.student (
    student_id             text PRIMARY KEY,
    programme_id           text             NOT NULL,      -- by natural key
    current_year           integer          NOT NULL CHECK (current_year BETWEEN 1 AND 10),
    current_term           text             NOT NULL,
    cpi                    double precision NOT NULL DEFAULT 0 CHECK (cpi BETWEEN 0 AND 10),
    terms_remaining        integer,
    remaining_slot_credits jsonb            NOT NULL DEFAULT '{}'::jsonb,
    credit_cap_overrides   jsonb            NOT NULL DEFAULT '{}'::jsonb,
    synthetic              boolean          NOT NULL DEFAULT true CHECK (synthetic),   -- no real students, ever
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'synthetic', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'seed',
    evidence_strength text NOT NULL DEFAULT 'graded' CHECK (evidence_strength IN ('assessed', 'graded', 'self_declared')),
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

-- Completed courses (with grade), backlogs and current registrations, one row each: the grades the jury edits.
CREATE TABLE student.course_record (
    student_id text NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    status     text NOT NULL CHECK (status IN ('completed', 'backlog', 'current')),
    code       text NOT NULL,               -- by natural key: may point at a course not ingested yet
    term       text NOT NULL DEFAULT '',    -- completed: term taken; backlog: term failed; current: ''
    grade      text NOT NULL DEFAULT '',
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'synthetic', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'seed',
    evidence_strength text NOT NULL DEFAULT 'graded' CHECK (evidence_strength IN ('assessed', 'graded', 'self_declared')),
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (student_id, status, code, term)
);

-- The recommender's other per-student documents. goals and preferences are inputs; mastery, plans and the
-- recommender-owned calendar are derived (read-only in the panel). Normalised further as their editors land.
CREATE TABLE student.engine_doc (
    student_id text  NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    part       text  NOT NULL CHECK (part IN ('goals', 'mastery', 'preferences', 'plans', 'calendar')),
    doc        jsonb NOT NULL,
    origin     text  NOT NULL DEFAULT 'seed',
    source_type text NOT NULL DEFAULT 'synthetic', ingest_run_id bigint REFERENCES ingest.ingest_run,
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (student_id, part)
);

SELECT admin.enable_history('kb', t) FROM unnest(ARRAY['programme', 'course', 'skill', 'topic', 'goal_profile',
    'resource', 'practice_item', 'assessment', 'opportunity', 'rule_setting']) AS t;
SELECT admin.enable_history('student', t) FROM unnest(ARRAY['student', 'course_record', 'engine_doc']) AS t;
