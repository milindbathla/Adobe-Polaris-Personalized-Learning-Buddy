-- 0005: the course -> skill rubric map (one workbook covering the whole catalogue). Loaded by
-- backend/app/ingest/skill_rubric.py.
--
-- Central layer, no target levels and, for now, no weights: the source's coverage weights and component
-- contributions are deliberately not ingested (weights get their own method later, D23). What is stored is which
-- course record covers which skill, how sure the source is (status), which of the skill's four components the
-- syllabus shows, and the catalogue wording behind each component.
--
--   rubric_skill        the 204 canonical skills, source ids S001..S204, with domain and the source's synonym cues.
--   rubric_component    the four components of each skill.
--   course_rubric_record one row per catalogue record the source screened (a repeated code has several records):
--                        mapping status, description quality, the credits / prerequisite cells as listed.
--   course_rubric_link  one row per (record, skill): explicit / conditional syllabus coverage, or a title lead
--                        (coverage unverified). Records with no match carry no link.
--   course_rubric_evidence one row per (record, skill, component): the matched wording and the catalogue excerpt.
--
-- Course codes are natural keys into kb.catalogue_course; a code the catalogue lacks is stored and reported as
-- pending_reference. These tables sit beside 0004's course_skill / course_skill_mapping (goal-workbook labels),
-- which are left as they are. Every table keeps history. Additive only.

CREATE TABLE kb.rubric_skill (
    id     text PRIMARY KEY,                          -- source id, e.g. "S004"
    name   text NOT NULL,
    domain text NOT NULL DEFAULT '',
    cues   jsonb NOT NULL DEFAULT '[]'::jsonb,       -- alternate terms and subject cues, as listed
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.rubric_component (
    id           text PRIMARY KEY,                    -- "<skill_id>.<component_no>", e.g. "S004.2"
    skill_id     text NOT NULL,
    component_no integer NOT NULL CHECK (component_no BETWEEN 1 AND 4),
    name         text NOT NULL,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.course_rubric_record (
    record_id          text PRIMARY KEY,              -- source record id, e.g. "CSE-041"
    course_code        text NOT NULL,
    title              text NOT NULL DEFAULT '',
    source_sheet       text NOT NULL DEFAULT '',      -- department sheet of the source catalogue
    mapping_status     text NOT NULL CHECK (mapping_status IN
                           ('scored', 'title_leads_only', 'no_match', 'insufficient_description')),
    description_status text NOT NULL CHECK (description_status IN ('available', 'limited', 'partial', 'missing')),
    repeated_code      boolean NOT NULL DEFAULT false, -- the source flags the code for review (repeated / slash-listed)
    credits_as_listed  text NOT NULL DEFAULT '',
    prereq_as_listed   text NOT NULL DEFAULT '',
    catalogue_cell     text NOT NULL DEFAULT '',
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.course_rubric_link (
    record_id           text NOT NULL,
    skill_id            text NOT NULL,
    course_code         text NOT NULL,
    status              text NOT NULL CHECK (status IN ('explicit', 'conditional', 'title_lead')),
    explicit_components jsonb NOT NULL DEFAULT '[]'::jsonb,   -- component names with explicit syllabus evidence
    optional_components jsonb NOT NULL DEFAULT '[]'::jsonb,   -- component names the syllabus marks optional
    evidence_preview    text NOT NULL DEFAULT '',
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (record_id, skill_id),
    CHECK (status <> 'title_lead' OR explicit_components = '[]'::jsonb)
);

CREATE TABLE kb.course_rubric_evidence (
    id             text PRIMARY KEY,                  -- "<record_id>|<component id>", e.g. "CSE-041|S004.2"
    record_id      text NOT NULL,
    course_code    text NOT NULL,
    skill_id       text NOT NULL,
    component_no   integer NOT NULL CHECK (component_no BETWEEN 1 AND 4),
    classification text NOT NULL CHECK (classification IN ('explicit', 'conditional')),
    matched_wording text NOT NULL DEFAULT '',
    excerpt        text NOT NULL DEFAULT '',
    catalogue_cell text NOT NULL DEFAULT '',
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE INDEX rubric_component_skill ON kb.rubric_component (skill_id);
CREATE INDEX course_rubric_record_code ON kb.course_rubric_record (course_code);
CREATE INDEX course_rubric_link_code ON kb.course_rubric_link (course_code);
CREATE INDEX course_rubric_link_skill ON kb.course_rubric_link (skill_id);
CREATE INDEX course_rubric_evidence_link ON kb.course_rubric_evidence (record_id, skill_id);

SELECT admin.enable_history('kb', t) FROM unnest(ARRAY['rubric_skill', 'rubric_component', 'course_rubric_record',
    'course_rubric_link', 'course_rubric_evidence']) AS t;
