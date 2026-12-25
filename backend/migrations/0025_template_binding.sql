-- 0025: reviewed template bindings (decision D54). A reviewed quantitative template (assessment_agent/generation_v2/
-- quantitative) is a method with no course of its own; a binding says that one course's exact syllabus topic is
-- taught with it, under which catalogue skills, in which formats and at which Bloom levels. Only status 'reviewed'
-- routes a slot to the template; 'draft' rows wait for a human (an admin edit) and 'retired' rows are kept for history.
--
--   kb.template_binding   seeded from data/seed/assessment_templates/bindings.json (backend/app/ingest/
--                         template_bindings.py, make reset). Global data (the same for every student, D34).
--
-- The topic is the kb.catalogue_course topic string exactly: the engine matches it verbatim (no drift). Course and
-- skills are natural keys (a course not yet ingested is a pending reference, CLAUDE.md 9.1). Additive only.

CREATE TABLE kb.template_binding (
    binding_id   text PRIMARY KEY CHECK (binding_id ~ '^[A-Za-z0-9_.@#-]+$'),
    template_id  text NOT NULL CHECK (template_id ~ '^[a-z0-9_]+$'),
    course_code  text NOT NULL,
    topic        text NOT NULL CHECK (btrim(topic) <> ''),
    skills       jsonb NOT NULL DEFAULT '[]'::jsonb,               -- catalogue skill ids the item may be filed under
    formats      jsonb NOT NULL DEFAULT '["numeric", "staged"]'::jsonb,
    bloom        jsonb NOT NULL DEFAULT '[3]'::jsonb,
    status       text NOT NULL CHECK (status IN ('draft', 'reviewed', 'retired')),
    review_note  text NOT NULL DEFAULT '',
    reviewed_by  text NOT NULL DEFAULT '',
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'synthetic', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'seed',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);
CREATE INDEX template_binding_course_topic ON kb.template_binding (course_code, topic) WHERE invalid_at IS NULL;

SELECT admin.enable_history('kb', 'template_binding');

GRANT SELECT ON kb.template_binding TO kb_reader;
