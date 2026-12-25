-- 0004: the course catalogue and the central course -> skill map. Loaded by backend/app/ingest/courses.py.
--
-- Central layer (one copy, no target levels): what each course is and which skills it teaches. The engine KB
-- (kb.course, kb.skill, kb.topic with depth, kb.goal_profile) is pulled from here per programme and goal later.
--
--   catalogue_course      both catalogue years; a code in both keeps the latest year's row. Source data:
--                         read-only in the panel, replaced by a re-ingest (CLAUDE.md 9.1).
--   catalogue_prereq      course -> course prerequisites from the course-skill workbooks' edge rules, deduplicated
--                         across goals. strength 5 = documented requirement (hard_group: same group on one course =
--                         OR, different = AND), 3 = reference to review (never gates).
--   course_workbook       one row per course-skill workbook (the source of the mapping).
--   course_skill          canonical course skills: the engine's sk_* ids plus the workbook labels left after
--                         dropping planning headings and merging variants.
--   course_skill_mapping  one row per (course, skill), weight per course sums to 1.
--
-- References are by natural key, like the rest of kb: a mapping or prerequisite naming a course that is not in the
-- catalogue is stored and reported as pending_reference. Every table keeps history. Additive only.

CREATE TABLE kb.catalogue_course (
    code                 text PRIMARY KEY,
    catalogue_year       text NOT NULL,              -- the year this row came from (latest wins)
    years                jsonb NOT NULL DEFAULT '[]'::jsonb,   -- every catalogue year listing the code
    in_current_catalogue boolean NOT NULL,
    dept                 text NOT NULL DEFAULT '',
    title                text NOT NULL,
    credits              jsonb NOT NULL DEFAULT '{}'::jsonb,   -- {L, T, P, D, C, raw}
    credits_total        double precision,           -- C of L-T-P-D-C; null where the source printed none
    content              text NOT NULL DEFAULT '',   -- syllabus text
    topics               jsonb NOT NULL DEFAULT '[]'::jsonb,   -- syllabus phrases as split by kb_builder
    textbooks            text NOT NULL DEFAULT '',   -- the catalogue's "references" (books), as printed
    prerequisites        jsonb,                      -- the catalogue's own {raw, codes, none_stated}, as printed
    cross_listed         jsonb NOT NULL DEFAULT '[]'::jsonb,
    also_listed_in       jsonb NOT NULL DEFAULT '[]'::jsonb,
    source_file          text NOT NULL DEFAULT '',
    source_page          integer,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.catalogue_prereq (
    id           text PRIMARY KEY,                   -- "<course_code><-<prereq_code>"
    course_code  text NOT NULL,
    prereq_code  text NOT NULL,
    strength     integer NOT NULL CHECK (strength IN (3, 5)),
    hard_group   text,                               -- strength 5 only, e.g. "OR:( MTH211 OR SDS211 OR MTH418 )"
    expression   text NOT NULL DEFAULT '',           -- the prerequisite expression as printed
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    CHECK (strength = 5 OR hard_group IS NULL)
);

CREATE TABLE kb.course_workbook (
    source_key text PRIMARY KEY,
    file_name  text NOT NULL,
    goals      integer NOT NULL DEFAULT 0,
    rows_read  integer NOT NULL DEFAULT 0,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.course_skill (
    id      text PRIMARY KEY,                        -- an engine id (sk_*) or "cs_<normalised label>"
    name    text NOT NULL,
    aliases jsonb NOT NULL DEFAULT '[]'::jsonb,      -- every source label merged into this skill
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.course_skill_mapping (
    course_code text NOT NULL,
    skill_id    text NOT NULL,
    weight      double precision NOT NULL CHECK (weight > 0 AND weight <= 1),
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (course_code, skill_id)
);

CREATE INDEX catalogue_course_dept ON kb.catalogue_course (dept);
CREATE INDEX catalogue_prereq_course ON kb.catalogue_prereq (course_code);
CREATE INDEX course_skill_mapping_skill ON kb.course_skill_mapping (skill_id);

SELECT admin.enable_history('kb', t) FROM unnest(ARRAY['catalogue_course', 'catalogue_prereq', 'course_workbook',
    'course_skill', 'course_skill_mapping']) AS t;
