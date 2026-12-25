-- 0002: goal taxonomy from the prerequisite-map workbooks (docs/assessment_non_course_evidence.md, section 3).
--
-- Source tables: workbooks, their goals, topics, edges and cited references; the canonical non-course skills; the
-- topic -> skill mapping. Derived table (read-only in the panel): the per-topic graph computed at ingest (waves,
-- Hard groups, ranked ancestors). Every table keeps history, the derived one too, so a re-ingest that changes
-- the graph leaves the earlier version behind. Ids are namespaced by source key
-- ("t1:G01-T001"), since topic ids repeat across workbooks. References between these tables are by natural key,
-- like the rest of kb. Additive only.

CREATE TABLE kb.goal_workbook (
    source_key text PRIMARY KEY,
    file_name  text NOT NULL,
    family     text NOT NULL CHECK (family IN ('older', 'newer')),
    goals      integer NOT NULL DEFAULT 0,
    topics     integer NOT NULL DEFAULT 0,
    edges      integer NOT NULL DEFAULT 0,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.workbook_goal (
    id          text PRIMARY KEY,            -- "<source_key>:<goal code>"
    source_key  text NOT NULL,
    code        text NOT NULL,
    name        text NOT NULL,
    note        text NOT NULL DEFAULT '',    -- applicability / coverage note from the Goal summary
    merged_into text,                        -- an existing goal_profile id or "survey:<code>"; null = stands alone
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

-- Canonical skills of the non-course map, shared across goals and workbooks.
CREATE TABLE kb.noncourse_skill (
    id      text PRIMARY KEY,                -- "nc_<normalised label>"
    name    text NOT NULL,
    aliases jsonb NOT NULL DEFAULT '[]'::jsonb,   -- every source label merged into this skill
    goals   jsonb NOT NULL DEFAULT '[]'::jsonb,   -- workbook goal ids that use it
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.workbook_topic (
    id                text PRIMARY KEY,      -- "<source_key>:<topic code>"
    source_key        text NOT NULL,
    goal_id           text NOT NULL,
    code              text NOT NULL,
    title             text NOT NULL,
    skill_label       text NOT NULL DEFAULT '',
    workbook_skill_id text,                  -- newer layout only, e.g. "t1:G01-S01"
    scope             text NOT NULL DEFAULT '',
    subtopics         text NOT NULL DEFAULT '',
    demonstration     text NOT NULL DEFAULT '',
    resources         jsonb NOT NULL DEFAULT '[]'::jsonb,  -- [{kind, title, note, url}]; urls are shown, never fetched
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.workbook_edge (
    id              text PRIMARY KEY,        -- "<source_key>:<edge id>"
    source_key      text NOT NULL,
    goal_id         text NOT NULL,
    prereq_topic_id text NOT NULL,
    target_topic_id text NOT NULL,
    strength        integer NOT NULL CHECK (strength IN (3, 4, 5)),   -- 5 Hard, 4 Recommended, 3 helpful (older)
    hard_group      text,                    -- Hard edges only; same group on one target = OR, different = AND
    enabled         boolean NOT NULL DEFAULT true,
    rationale       text NOT NULL DEFAULT '',
    route_note      text NOT NULL DEFAULT '',
    evidence_basis  text NOT NULL DEFAULT '',
    reference_ids   jsonb NOT NULL DEFAULT '[]'::jsonb,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    CHECK (strength = 5 OR hard_group IS NULL)
);

CREATE TABLE kb.workbook_reference (
    id         text PRIMARY KEY,             -- "<source_key>:REFnn"
    source_key text NOT NULL,
    title      text NOT NULL DEFAULT '',
    url        text NOT NULL DEFAULT '',
    note       text NOT NULL DEFAULT '',
    accessed   text NOT NULL DEFAULT '',
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

-- The generated mapping (3.4): final on write, no review status (DECISIONS D14).
CREATE TABLE kb.topic_skill_mapping (
    topic_id           text PRIMARY KEY,     -- a workbook_topic id
    source_key         text NOT NULL,
    noncourse_skill_id text NOT NULL,
    course_links       jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{skill_id, weight}], weights sum to 1; [] = no overlap
    evidence_class     text NOT NULL CHECK (evidence_class IN ('A', 'B', 'C', 'D', 'F', 'N')),
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

-- Derived at ingest (backend/app/ingest/graph.py); recomputed on re-ingest. Read-only in the panel.
CREATE TABLE kb.workbook_topic_graph (
    topic_id       text PRIMARY KEY,
    source_key     text NOT NULL,
    goal_id        text NOT NULL,
    hard_wave      integer NOT NULL,
    suggested_wave integer NOT NULL,
    hard_groups    jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [[option, ...], ...]: AND of ORs
    ancestors      jsonb NOT NULL DEFAULT '[]'::jsonb,   -- ranked [{topic_id, strength, hops, required}]
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE INDEX workbook_topic_goal ON kb.workbook_topic (goal_id);
CREATE INDEX workbook_edge_goal ON kb.workbook_edge (goal_id);
CREATE INDEX workbook_edge_target ON kb.workbook_edge (target_topic_id);
CREATE INDEX topic_skill_mapping_nc ON kb.topic_skill_mapping (noncourse_skill_id);

SELECT admin.enable_history('kb', t) FROM unnest(ARRAY['goal_workbook', 'workbook_goal', 'noncourse_skill',
    'workbook_topic', 'workbook_edge', 'workbook_reference', 'topic_skill_mapping', 'workbook_topic_graph']) AS t;
