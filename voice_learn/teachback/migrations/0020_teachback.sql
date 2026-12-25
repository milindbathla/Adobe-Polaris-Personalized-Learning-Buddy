-- 0020: the teach-back evaluator (the student explains an NPTEL lecture back; graded against a lecture rubric).
-- Design: TEACHBACK_DATABASE_DESIGN_updated.md (Approach B-Lite). Local reference implementation: teachback/
-- (SQLite, same tables and columns). Run with `make migrate`; needs 0001 (admin.enable_history, student.student)
-- and 0007 (role kb_reader).
--
--   teachback.lecture_rubric       one rubric per NPTEL lecture: the points, links, misconceptions, questions and
--                                  transfer questions a student's explanation is graded against. Built offline by
--                                  an LLM from the lecture transcript and checked automatically (build_report).
--                                  Only 'auto_generated' and 'reviewed' rubrics are used for grading.
--   teachback.nptel_lecture_skill  derived: which skills a lecture teaches, with a coverage weight (the mastery
--                                  update is split across them). Rebuilt with the rubric, so no history.
--   teachback.session              one teach-back session (one student, one lecture), with its limits and result.
--                                  engine_state holds the grader's running state while the session is active.
--   teachback.turn                 one answer as the student gave it (append-only, no grades).
--   teachback.turn_result          the grading of one turn (derived; re-gradable from teachback.turn).
--   teachback.lecture_status       per student and lecture: learning / developing / proficient / mastered.
--   teachback.mastery_push         one mastery update per (session, skill), 'pending' until the assessment
--                                  engine applies it to its BKT state (assessment.engine_state).
--
-- Lectures (course_id, lecture_number) and skills (skill_id) are stored by natural key with no foreign key, like
-- kb.nptel_topic_link: an NPTEL re-ingest or a skill rename must not be blocked by teach-back rows, and the reader
-- drops a reference that no longer resolves. Students reference student.student, like assessment.session.
-- Facts keep history (<table>_history); turns, results and pushes are append-only. Additive only.

CREATE SCHEMA IF NOT EXISTS teachback;

-- ---------------------------------------------------------------- rubrics (content, built offline)
CREATE TABLE teachback.lecture_rubric (
    course_id            text    NOT NULL,                     -- kb.nptel_lecture, by natural key
    lecture_number       integer NOT NULL CHECK (lecture_number > 0),
    lecture_title        text    NOT NULL,
    course_title         text    NOT NULL DEFAULT '',
    status               text    NOT NULL CHECK (status IN ('draft', 'auto_generated', 'reviewed', 'retired')),
    source_kind          text    NOT NULL CHECK (source_kind IN ('transcript', 'summary')),
    core_gist            text    NOT NULL,
    gist_phrasings       jsonb   NOT NULL DEFAULT '[]'::jsonb,
    opening_question     text    NOT NULL,
    opening_variants     jsonb   NOT NULL DEFAULT '[]'::jsonb,  -- other wordings; a retest gets an unused one
    core_points          jsonb   NOT NULL DEFAULT '[]'::jsonb,  -- [{id, core, text, phrasings, key_terms, source_quotes, ask_prompt, gives_away}]
    causal_links         jsonb   NOT NULL DEFAULT '[]'::jsonb,  -- [{id, from_id, to_id, core, text, phrasings, source_quotes, probe_prompt, gives_away}]
    misconceptions       jsonb   NOT NULL DEFAULT '[]'::jsonb,  -- [{id, claim, correction, phrasings, source_quotes, clarify_prompt, gives_away}]
    textbook_definitions jsonb   NOT NULL DEFAULT '[]'::jsonb,  -- verbatim lecture definitions (recitation check)
    transfer_questions   jsonb   NOT NULL DEFAULT '[]'::jsonb,  -- [{prompt, expected_answer}]: one per session, rotating
    skill_weights        jsonb   NOT NULL DEFAULT '[]'::jsonb,  -- [{skill_id, label, weight}]
    rho                  double precision NOT NULL DEFAULT 1.0,
    max_turns            integer NOT NULL DEFAULT 6 CHECK (max_turns >= 1),
    max_asks             integer NOT NULL DEFAULT 2 CHECK (max_asks >= 1),
    max_off_topic_streak integer NOT NULL DEFAULT 3 CHECK (max_off_topic_streak >= 1),
    source_hash          text    NOT NULL DEFAULT '',           -- hash of what it was built from; a change means rebuild
    build_report         jsonb   NOT NULL DEFAULT '{}'::jsonb,  -- automatic checks, self-test, models, prompt version
    generated_by         text    NOT NULL DEFAULT '',           -- 'llm:<model>' or 'human'
    CHECK (jsonb_typeof(core_points) = 'array' AND jsonb_typeof(causal_links) = 'array'
           AND jsonb_typeof(misconceptions) = 'array' AND jsonb_typeof(transfer_questions) = 'array'),
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'builder',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (course_id, lecture_number)
);
CREATE INDEX lecture_rubric_status ON teachback.lecture_rubric (status);

CREATE TABLE teachback.nptel_lecture_skill (
    course_id          text    NOT NULL,
    lecture_number     integer NOT NULL CHECK (lecture_number > 0),
    skill_id           text    NOT NULL,                       -- kb.skill, by natural key ('nptel:<slug>' until mapped)
    topic_id           text,
    nptel_skill_label  text    NOT NULL DEFAULT '',
    coverage_weight    double precision NOT NULL CHECK (coverage_weight > 0 AND coverage_weight <= 1),
    mapping_source     text    NOT NULL CHECK (mapping_source IN ('nptel_label', 'topic_link', 'concept_match', 'admin')),
    built_at           timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (course_id, lecture_number, skill_id)
);
CREATE INDEX nptel_lecture_skill_skill ON teachback.nptel_lecture_skill (skill_id);

-- ---------------------------------------------------------------- sessions (student data)
CREATE TABLE teachback.session (
    session_id           text    PRIMARY KEY,                  -- 's-<16 hex>'
    student_id           text    NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    course_id            text    NOT NULL,
    lecture_number       integer NOT NULL CHECK (lecture_number > 0),
    rubric_version       integer NOT NULL,                     -- the lecture_rubric version graded against
    status               text    NOT NULL CHECK (status IN ('active', 'completed', 'abandoned')),
    stop_reason          text    NOT NULL DEFAULT '' CHECK (stop_reason IN ('', 'all_covered', 'max_turns',
                             'max_asks_exhausted', 'off_topic_streak', 'student_ended', 'abandoned')),
    turn_count           integer NOT NULL DEFAULT 0 CHECK (turn_count >= 0),
    max_turns            integer NOT NULL DEFAULT 6 CHECK (max_turns >= 1),
    max_asks             integer NOT NULL DEFAULT 2 CHECK (max_asks >= 1),
    off_topic_streak     integer NOT NULL DEFAULT 0 CHECK (off_topic_streak >= 0),
    max_off_topic_streak integer NOT NULL DEFAULT 3 CHECK (max_off_topic_streak >= 1),
    ask_counts           jsonb   NOT NULL DEFAULT '{}'::jsonb,  -- question family -> times asked
    final_solo_level     text    NOT NULL DEFAULT '' CHECK (final_solo_level IN ('', 'prestructural', 'unistructural',
                             'multistructural', 'relational', 'extended_abstract')),
    final_score_s        double precision CHECK (final_score_s IS NULL OR final_score_s BETWEEN 0 AND 100),
    grading_confidence   double precision CHECK (grading_confidence IS NULL OR grading_confidence BETWEEN 0 AND 1),
    summary_doc          jsonb   NOT NULL DEFAULT '{}'::jsonb,  -- engine state (rubric snapshot, credit), last summary, score
    started_at           timestamptz NOT NULL DEFAULT now(),
    finished_at          timestamptz,
    CHECK (turn_count <= max_turns AND off_topic_streak <= max_off_topic_streak),
    CHECK ((status = 'active') = (finished_at IS NULL)),
    origin text NOT NULL DEFAULT 'engine',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);
CREATE INDEX session_student_lecture ON teachback.session (student_id, course_id, lecture_number, started_at);
CREATE INDEX session_active ON teachback.session (status) WHERE status = 'active';

CREATE TABLE teachback.turn (
    turn_id           text    PRIMARY KEY,                     -- '<session_id>-t<seq>'
    session_id        text    NOT NULL REFERENCES teachback.session,
    seq               integer NOT NULL CHECK (seq >= 1),
    client_turn_id    text    NOT NULL,                        -- idempotency key from the client
    prompt_kind       text    NOT NULL CHECK (prompt_kind IN ('opening', 'ask_point', 'probe_link',
                          'clarify_misconception', 'transfer', 'rephrase', 'own_words', 'contradiction')),
    target_item_id    text    NOT NULL DEFAULT '',
    examiner_prompt   text    NOT NULL,
    input_mode        text    NOT NULL DEFAULT 'text' CHECK (input_mode IN ('voice', 'text')),
    raw_transcript    text    NOT NULL DEFAULT '',              -- what speech-to-text produced
    student_text      text    NOT NULL CHECK (btrim(student_text) <> ''),  -- what was graded (edited or typed)
    transcript_edited boolean GENERATED ALWAYS AS (raw_transcript <> '' AND raw_transcript <> student_text) STORED,
    asr_confidence    double precision CHECK (asr_confidence IS NULL OR asr_confidence BETWEEN 0 AND 1),
    audio_duration_s  double precision CHECK (audio_duration_s IS NULL OR audio_duration_s >= 0),
    audio_ref         text    NOT NULL DEFAULT '',
    created_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (session_id, seq),
    UNIQUE (session_id, client_turn_id)
);

CREATE TABLE teachback.turn_result (
    turn_id             text    PRIMARY KEY REFERENCES teachback.turn,
    session_id          text    NOT NULL REFERENCES teachback.session,
    seq                 integer NOT NULL CHECK (seq >= 1),
    grader_version      text    NOT NULL DEFAULT 'g2',          -- g2: the LLM judges every item, NLI is the fallback
    is_off_topic        boolean NOT NULL DEFAULT false,
    verbatim_score      double precision NOT NULL DEFAULT 0 CHECK (verbatim_score BETWEEN 0 AND 1),
    item_verdicts       jsonb   NOT NULL DEFAULT '{}'::jsonb,   -- item id -> {expressed, decided_by, llm_verdict, reason, evidence}
    analysis            jsonb   NOT NULL DEFAULT '{}'::jsonb,   -- sentences, NLI scores, LLM meta, summary, the response sent
    solo_level_after    text    NOT NULL CHECK (solo_level_after IN ('prestructural', 'unistructural',
                            'multistructural', 'relational', 'extended_abstract')),
    score_s_after       double precision NOT NULL CHECK (score_s_after BETWEEN 0 AND 100),
    next_action         text    NOT NULL CHECK (next_action IN ('ask_point', 'probe_link', 'clarify_misconception',
                            'transfer', 'rephrase', 'own_words', 'contradiction', 'finish')),
    next_target_item_id text    NOT NULL DEFAULT '',
    next_prompt_text    text    NOT NULL DEFAULT '',
    graded_at           timestamptz NOT NULL DEFAULT now(),
    UNIQUE (session_id, seq)
);

-- ---------------------------------------------------------------- outcomes
CREATE TABLE teachback.lecture_status (
    student_id            text    NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    course_id             text    NOT NULL,
    lecture_number        integer NOT NULL CHECK (lecture_number > 0),
    status                text    NOT NULL CHECK (status IN ('not_assessed', 'learning', 'developing', 'proficient',
                              'mastered', 'review_due')),
    provisional           boolean NOT NULL DEFAULT true,         -- decided on a rubric nobody has reviewed yet
    best_score_s          double precision NOT NULL DEFAULT 0 CHECK (best_score_s BETWEEN 0 AND 100),
    last_score_s          double precision CHECK (last_score_s IS NULL OR last_score_s BETWEEN 0 AND 100),
    last_solo_level       text    NOT NULL DEFAULT '',
    sessions_completed    integer NOT NULL DEFAULT 0 CHECK (sessions_completed >= 0),
    last_session_id       text    REFERENCES teachback.session,
    proficient_since      timestamptz,
    review_due_at         timestamptz,                          -- set when mastered (+28 days)
    used_opening_variants jsonb   NOT NULL DEFAULT '[]'::jsonb,  -- indexes into [opening_question] + opening_variants
    origin text NOT NULL DEFAULT 'engine',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (student_id, course_id, lecture_number)
);

CREATE TABLE teachback.mastery_push (
    push_id         text    PRIMARY KEY,                       -- '<session_id>:<skill_id>': the idempotency key
    session_id      text    NOT NULL REFERENCES teachback.session,
    student_id      text    NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    skill_id        text    NOT NULL,                          -- kb.skill, by natural key
    score_y         double precision NOT NULL CHECK (score_y BETWEEN 0 AND 1),           -- S / 100
    evidence_weight double precision NOT NULL CHECK (evidence_weight BETWEEN 0 AND 1),   -- 0.8 reviewed / 0.4 not, x confidence x coverage
    bkt_p_before    double precision CHECK (bkt_p_before IS NULL OR bkt_p_before BETWEEN 0 AND 1),
    bkt_p_after     double precision CHECK (bkt_p_after IS NULL OR bkt_p_after BETWEEN 0 AND 1),
    status          text    NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'applied', 'failed')),
    last_error      text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    applied_at      timestamptz,
    CHECK ((status = 'applied') = (applied_at IS NOT NULL))
);
CREATE INDEX mastery_push_pending ON teachback.mastery_push (created_at) WHERE status = 'pending';

-- rubric edits and status changes keep history; sessions change every turn and are reconstructable from
-- turn + turn_result, so they get none
SELECT admin.enable_history('teachback', t) FROM unnest(ARRAY['lecture_rubric', 'lecture_status']) AS t;

-- rubrics are course content, readable like the rest of the KB; student rows are not
GRANT USAGE ON SCHEMA teachback TO kb_reader;
GRANT SELECT ON teachback.lecture_rubric, teachback.nptel_lecture_skill TO kb_reader;
