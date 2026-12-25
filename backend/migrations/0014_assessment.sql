-- 0014: the assessment engine's own state in Postgres (CLAUDE.md section 3, step S0.3) and its seed problems in the
-- KB. Decision D33. Before this the engine kept JSON files under assessment_agent/data; those are gone.
--
--   assessment.engine_state  one row per student: the BKT / Elo / Bloom-band mastery / calibration state document
--                            (assessment_agent.engine.engine_to_dict). The student is the shared student record
--                            (student.student); there is no separate assessment registration any more.
--   assessment.item          the item bank: validated and rejected items with their validator verdicts. Columns
--                            are the fields the panel filters on; the full item is ``doc``.
--   assessment.session       one assessment session (blueprint, pool, serve rule, result); its attempts are rows
--                            of assessment.attempt, not part of ``doc``.
--   assessment.attempt       one answered item: score, evidence weight, failure layer; the full record is ``doc``.
--                            The admin edits evidence here (CLAUDE.md 9.3: inputs, never derived state).
--   assessment.job           background generation jobs (operational, no history).
--   kb.assessment_seed       curated seed problems that ground question generation (was data/kb/question_bank;
--                            that folder is now the seed for this table).
-- Facts keep history (<table>_history). Additive only.

CREATE SCHEMA IF NOT EXISTS assessment;

CREATE TABLE assessment.engine_state (
    student_id  text  PRIMARY KEY REFERENCES student.student ON UPDATE CASCADE,
    state       jsonb NOT NULL,
    origin      text  NOT NULL DEFAULT 'engine',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE assessment.item (
    item_id         text PRIMARY KEY,
    status          text NOT NULL,                       -- validated | rejected | draft
    format          text NOT NULL,
    skill_primary   text NOT NULL,
    skill_secondary text,
    bloom_level     integer NOT NULL CHECK (bloom_level BETWEEN 1 AND 6),
    course_code     text NOT NULL DEFAULT '',
    topic           text NOT NULL DEFAULT '',
    student_id      text,                                -- the student the item was generated for (may be null)
    assessment_type text,
    doc             jsonb NOT NULL,
    origin          text NOT NULL DEFAULT 'engine',
    created_at      timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);
CREATE INDEX assessment_item_student ON assessment.item (student_id, status);
CREATE INDEX assessment_item_skill ON assessment.item (skill_primary, bloom_level);

CREATE TABLE assessment.session (
    session_id      text PRIMARY KEY,
    student_id      text NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    assessment_type text NOT NULL,
    status          text NOT NULL,                       -- open | finished
    doc             jsonb NOT NULL,                      -- everything but the attempts
    created_at      text,                                -- the engine's clock (ISO text, as the engine writes it)
    finished_at     text,
    origin          text NOT NULL DEFAULT 'engine',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);
CREATE INDEX assessment_session_student ON assessment.session (student_id, created_at);

CREATE TABLE assessment.attempt (
    attempt_id      text PRIMARY KEY,                    -- <session_id>-att<seq>: the idempotency key
    session_id      text NOT NULL REFERENCES assessment.session ON UPDATE CASCADE,
    student_id      text NOT NULL,
    item_id         text NOT NULL,
    seq             integer NOT NULL,
    score           double precision NOT NULL CHECK (score BETWEEN 0 AND 1),
    evidence_weight double precision NOT NULL CHECK (evidence_weight BETWEEN 0 AND 1),
    failure_layer   text NOT NULL DEFAULT '',
    doc             jsonb NOT NULL,
    origin          text NOT NULL DEFAULT 'engine',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    UNIQUE (session_id, seq)
);
CREATE INDEX assessment_attempt_student ON assessment.attempt (student_id);

CREATE TABLE assessment.job (
    job_id      text PRIMARY KEY,
    student_id  text,
    status      text NOT NULL,
    doc         jsonb NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE kb.assessment_seed (
    seed_id         text PRIMARY KEY CHECK (seed_id ~ '^[A-Za-z0-9_.-]+$'),
    course_code     text NOT NULL,
    status          text NOT NULL CHECK (status IN ('draft', 'reviewed', 'retired')),
    kind            text NOT NULL CHECK (kind IN ('numeric', 'conceptual', 'code')),
    skill_primary   text NOT NULL,
    doc             jsonb NOT NULL,                      -- the seed as data/seed/assessment_seeds/<course>/*.json
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'synthetic', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'seed',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

SELECT admin.enable_history('assessment', t) FROM unnest(ARRAY['engine_state', 'item', 'session', 'attempt']) AS t;
SELECT admin.enable_history('kb', 'assessment_seed');

GRANT SELECT ON kb.assessment_seed TO kb_reader;
