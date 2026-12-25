-- 0013: the pre-approved MOOC / NPTEL course list (credit transfer as open electives) and which engine-KB topics
-- each approved course covers. Decision D31.
--
--   nptel_approved_course  one row per (course_id, dept) as the list gives it: a course can be listed under two
--                          departments (cross-listed). Loaded by backend/app/ingest/nptel_approved.py from the
--                          list's PDF. credits and slot_type come from the list's rule (seed config), stored per row
--                          so an admin can change one course. A course_id the NPTEL catalogue (kb.nptel_course)
--                          lacks is a pending reference, not a reject (CLAUDE.md 9.1).
--   nptel_course_topic     derived: topics an approved course covers, built offline by
--                          backend/app/ingest/nptel_topics.py from stored vectors (its lectures, and the course's
--                          own vector). Rebuilt wholesale, no history, like nptel_topic_link (0012).
-- Additive only.

CREATE TABLE kb.nptel_approved_course (
    course_id       text NOT NULL CHECK (btrim(course_id) <> ''),
    dept            text NOT NULL,
    title           text NOT NULL CHECK (btrim(title) <> ''),
    hours           integer CHECK (hours >= 0),
    weeks           integer CHECK (weeks >= 0),
    credits         integer NOT NULL CHECK (credits > 0),     -- institute credits (the engine scales them)
    slot_type       text NOT NULL DEFAULT 'OE',
    list_name       text NOT NULL,
    row_no          integer,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,   -- extra.alt_titles
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (course_id, dept)
);

CREATE TABLE kb.nptel_course_topic (
    course_id   text NOT NULL,
    topic_id    text NOT NULL,
    lectures    integer NOT NULL CHECK (lectures >= 0),   -- lectures scoring >= the build's lecture floor
    best_score  double precision NOT NULL,                -- best lecture score for this topic
    course_score double precision NOT NULL,               -- the course vector's score for this topic
    method      text NOT NULL,                            -- lectures | course | both
    model       text NOT NULL,
    built_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (course_id, topic_id)
);

CREATE INDEX nptel_course_topic_topic ON kb.nptel_course_topic (topic_id);

SELECT admin.enable_history('kb', 'nptel_approved_course');

GRANT SELECT ON kb.nptel_approved_course, kb.nptel_course_topic TO kb_reader;
