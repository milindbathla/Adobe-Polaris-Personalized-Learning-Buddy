-- 0011: the NPTEL open-course catalogue (courses and their lectures), searched by similarity for "which course /
-- which lecture covers X". Loaded by backend/app/ingest/nptel.py; decisions in docs/DECISIONS.md D27.
--
--   nptel_course     one row per course. Key: the source course_id as given (a 9-digit NPTEL number, or a YouTube
--                    playlist id for 40 older courses; id_kind says which). department is normalised through the
--                    seed config's map, department_raw keeps the source spelling. The source's skills_acquired list
--                    is not modelled (user decision): it is kept in extra.skills_acquired, without its video links.
--                    No credit eligibility: the source has none (planning use comes later, with that data).
--   nptel_lecture    one row per (course, lecture number). link_kind tells a real video from a link to the course
--                    page; summary_quality marks filler summaries, which are left out of the embedding text.
--   nptel_embedding  derived: one vector per (owner, model), owners are courses and lectures ("<course_id>#<n>").
--                    No history, like kb.career_embedding (D24).
-- Additive only.

CREATE TABLE kb.nptel_course (
    course_id       text PRIMARY KEY,
    id_kind         text NOT NULL CHECK (id_kind IN ('nptel', 'playlist')),
    title           text NOT NULL CHECK (btrim(title) <> ''),
    department      text NOT NULL,                 -- normalised code, 'other' when the map has no entry
    department_raw  text NOT NULL DEFAULT '',
    description     text NOT NULL DEFAULT '',
    prerequisites   jsonb NOT NULL DEFAULT '[]'::jsonb,   -- free text, not linked to kb.skill
    topics          jsonb NOT NULL DEFAULT '[]'::jsonb,   -- the course-level module titles
    total_lectures  integer NOT NULL CHECK (total_lectures >= 0),
    video_hours     double precision NOT NULL DEFAULT 0 CHECK (video_hours >= 0),
    course_url      text NOT NULL DEFAULT '',
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,   -- extra.skills_acquired
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.nptel_lecture (
    course_id       text NOT NULL,
    lecture_number  integer NOT NULL CHECK (lecture_number > 0),
    title           text NOT NULL DEFAULT '',
    video_url       text NOT NULL DEFAULT '',
    link_kind       text NOT NULL CHECK (link_kind IN ('video', 'course_page', 'other', 'none')),
    duration_s      integer CHECK (duration_s >= 0),           -- NULL when the source duration is unreadable
    summary         text NOT NULL DEFAULT '',
    summary_quality text NOT NULL CHECK (summary_quality IN ('ok', 'placeholder')),
    key_concepts    jsonb NOT NULL DEFAULT '[]'::jsonb,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (course_id, lecture_number)
);

CREATE TABLE kb.nptel_embedding (
    owner_kind  text NOT NULL CHECK (owner_kind IN ('course', 'lecture')),
    owner_id    text NOT NULL,                   -- a course_id, or "<course_id>#<lecture_number>"
    model       text NOT NULL,
    text_hash   text NOT NULL,
    dims        integer NOT NULL CHECK (dims > 0),
    vector      real[] NOT NULL CHECK (cardinality(vector) = dims),
    embedded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_kind, owner_id, model)
);

CREATE INDEX nptel_course_department ON kb.nptel_course (department);
CREATE INDEX nptel_lecture_course ON kb.nptel_lecture (course_id);

SELECT admin.enable_history('kb', t) FROM unnest(ARRAY['nptel_course', 'nptel_lecture']) AS t;
