-- 0022: teach-back lecture content moves to kb (decision D51). A lecture rubric and a lecture's skills are the same
-- for every student, so they are global data and belong in kb (D34, CLAUDE.md section 3), next to kb.nptel_lecture
-- they are built from. Student activity (session, turn, turn_result, lecture_status, mastery_push) stays in the
-- teachback schema (0021).
--
--   kb.nptel_lecture_rubric  one rubric per NPTEL lecture, built by voice_learn/teachback from the lecture's summary
--                            and key concepts. Same columns as teachback.lecture_rubric (0021). Admin-editable,
--                            keeps history.
--   kb.nptel_lecture_skill   which engine skills (sk_* / nc_* / cs_*) a lecture teaches, with a coverage weight that
--                            sums to 1 per lecture. Built in three steps (voice_learn/teachback/skills.py), each
--                            candidate gated by its evidence:
--                              topic_link   kb.nptel_topic_link -> the topic's skills (kb.topic.teaches,
--                                           kb.topic_skill_mapping)
--                              skill_group  inherited from another lecture of the same skills_acquired group
--                              embedding    the lecture's stored vector against the skills' stored vectors
--                            plus nptel_label (an NPTEL skill label no step could map; never pushed to mastery)
--                            and admin (an admin's row, never replaced by a rebuild). Derived, so no history.
--
-- Lectures and skills are natural keys with no foreign key, like kb.nptel_topic_link (an NPTEL re-ingest or a skill
-- rename is never blocked). teachback.lecture_rubric and teachback.nptel_lecture_skill are empty and no longer used;
-- they stay because migrations are additive in this phase. Additive only.

CREATE TABLE kb.nptel_lecture_rubric (
    course_id            text    NOT NULL,                     -- kb.nptel_lecture, by natural key
    lecture_number       integer NOT NULL CHECK (lecture_number > 0),
    lecture_title        text    NOT NULL,
    course_title         text    NOT NULL DEFAULT '',
    status               text    NOT NULL CHECK (status IN ('draft', 'auto_generated', 'reviewed', 'retired')),
    source_kind          text    NOT NULL CHECK (source_kind IN ('transcript', 'summary')),
    core_gist            text    NOT NULL,
    gist_phrasings       jsonb   NOT NULL DEFAULT '[]'::jsonb,
    opening_question     text    NOT NULL,
    opening_variants     jsonb   NOT NULL DEFAULT '[]'::jsonb,
    core_points          jsonb   NOT NULL DEFAULT '[]'::jsonb,
    causal_links         jsonb   NOT NULL DEFAULT '[]'::jsonb,
    misconceptions       jsonb   NOT NULL DEFAULT '[]'::jsonb,
    textbook_definitions jsonb   NOT NULL DEFAULT '[]'::jsonb,
    transfer_questions   jsonb   NOT NULL DEFAULT '[]'::jsonb,
    skill_weights        jsonb   NOT NULL DEFAULT '[]'::jsonb,  -- snapshot of kb.nptel_lecture_skill at build time
    rho                  double precision NOT NULL DEFAULT 1.0,
    max_turns            integer NOT NULL DEFAULT 6 CHECK (max_turns >= 1),
    max_asks             integer NOT NULL DEFAULT 2 CHECK (max_asks >= 1),
    max_off_topic_streak integer NOT NULL DEFAULT 3 CHECK (max_off_topic_streak >= 1),
    source_hash          text    NOT NULL DEFAULT '',
    build_report         jsonb   NOT NULL DEFAULT '{}'::jsonb,
    generated_by         text    NOT NULL DEFAULT '',
    CHECK (jsonb_typeof(core_points) = 'array' AND jsonb_typeof(causal_links) = 'array'
           AND jsonb_typeof(misconceptions) = 'array' AND jsonb_typeof(transfer_questions) = 'array'),
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'builder',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (course_id, lecture_number)
);
CREATE INDEX nptel_lecture_rubric_status ON kb.nptel_lecture_rubric (status);

CREATE TABLE kb.nptel_lecture_skill (
    course_id          text    NOT NULL,
    lecture_number     integer NOT NULL CHECK (lecture_number > 0),
    skill_id           text    NOT NULL,                       -- sk_* / nc_* / cs_*; 'nptel:<slug>' when unmapped
    topic_id           text,                                   -- the kb.topic / kb.workbook_topic it came through
    nptel_skill_label  text    NOT NULL DEFAULT '',             -- the course's skills_acquired label, for display
    coverage_weight    double precision NOT NULL CHECK (coverage_weight > 0 AND coverage_weight <= 1),
    mapping_source     text    NOT NULL CHECK (mapping_source IN ('topic_link', 'skill_group', 'embedding',
                                                                  'nptel_label', 'admin')),
    score              double precision CHECK (score IS NULL OR score BETWEEN -1 AND 1),  -- the evidence: link / cosine
    origin             text    NOT NULL DEFAULT 'builder',      -- 'admin': kept by every rebuild
    extra              jsonb   NOT NULL DEFAULT '{}'::jsonb,
    built_at           timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (course_id, lecture_number, skill_id),
    CHECK ((mapping_source = 'nptel_label') = (skill_id LIKE 'nptel:%'))
);
CREATE INDEX nptel_lecture_skill_skill ON kb.nptel_lecture_skill (skill_id);

SELECT admin.enable_history('kb', 'nptel_lecture_rubric');

GRANT SELECT ON kb.nptel_lecture_rubric, kb.nptel_lecture_skill TO kb_reader;

COMMENT ON TABLE teachback.lecture_rubric IS 'Unused since 0022: superseded by kb.nptel_lecture_rubric. Empty; kept because migrations are additive.';
COMMENT ON TABLE teachback.nptel_lecture_skill IS 'Unused since 0022: superseded by kb.nptel_lecture_skill. Empty; kept because migrations are additive.';
