-- 0015: global reference data that was still read as JSON at runtime (docs/DATA_SCOPE.md change 1, decisions D34,
-- D35). Loaded by backend/app/ingest/reference.py; the JSON files stay as seed input only (CLAUDE.md section 3).
--
--   rulebook, rule, rule_vocabulary   the UG rulebook (source: data/iit_ug_rules.json). One rule row per rule
--                                     id. Formulas and vocabulary are compiled and linted by the recommender's
--                                     rulebook loader on read, exactly as from the file.
--   offering                          which courses run in which term (source: data/kb/offerings/). One row per
--                                     (term, code, section). Meeting days, times and rooms are NOT stored (D35):
--                                     the student tells the buddy their class times, which go into their
--                                     calendar.
--   academic_event                    every academic-calendar event (source: data/kb/calendar/). The Calendar
--                                     Object shows only the kinds in config/thresholds.yaml
--                                     (calendar.institute_events); the kernel and chat may read all of them.
--   competitive_exam                  GATE, GRE and other exams (source: data/seed/competitive_exams/). Not put on
--                                     any calendar automatically: the buddy suggests exams matching the
--                                     student's goal tags, and an exam the student picks becomes an event in
--                                     their own calendar (D35).
-- Additive only.

CREATE TABLE kb.rulebook (
    rulebook_id     text PRIMARY KEY,                  -- 'ug'
    title           text NOT NULL DEFAULT '',          -- the source document's name and version
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.rule (
    rulebook_id         text NOT NULL,
    rule_id             text NOT NULL CHECK (btrim(rule_id) <> ''),
    text                text NOT NULL DEFAULT '',
    formula             text,                          -- NULL: not formalised (unformalized_reason says why)
    hard                boolean NOT NULL DEFAULT true,
    weight              integer NOT NULL DEFAULT 1,
    per_instance        boolean NOT NULL DEFAULT false,
    enabled             boolean NOT NULL DEFAULT true,
    unformalized_reason text,
    source              text NOT NULL DEFAULT '',      -- the manual's section reference
    metadata            jsonb NOT NULL DEFAULT '{}'::jsonb,   -- section, scope, waivable_by_sugc, assumptions, ...
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (rulebook_id, rule_id)
);

CREATE TABLE kb.rule_vocabulary (
    rulebook_id     text NOT NULL,
    key             text NOT NULL,                     -- parameters, durations, plan_facts, plan_fact_defaults,
                                                       -- course_attributes, semester_attributes
    value           jsonb NOT NULL,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (rulebook_id, key)
);

CREATE TABLE kb.offering (
    term            text NOT NULL,                     -- '2026-27-I'
    code            text NOT NULL CHECK (btrim(code) <> ''),
    section         text NOT NULL DEFAULT '',          -- the source's group (A, B, ...); '' when not split
    term_alias      text NOT NULL,                     -- '2026-ODD', the engines' term convention
    parity          text NOT NULL CHECK (parity IN ('ODD', 'EVEN', 'SUMMER')),
    title           text NOT NULL DEFAULT '',
    branch          text NOT NULL DEFAULT '',
    slot            text NOT NULL DEFAULT '',          -- the slot name only (OE-1, CORE 12); no meeting times
    lecture         double precision,                  -- L-T-P-D(C) from the schedule
    tutorial        double precision,
    practical       double precision,
    design          double precision,
    credits         double precision CHECK (credits >= 0),
    credits_raw     text NOT NULL DEFAULT '',
    course_types    jsonb NOT NULL DEFAULT '[]'::jsonb,   -- DC, DE, OE, IC, SO, ...
    half            text NOT NULL CHECK (half IN ('full', 'first', 'second')),
    mode_raw        text NOT NULL DEFAULT '',          -- the source's mode text, before normalising to half
    catalogue_code  text,                              -- the matching kb.catalogue_course code, when known
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (term, code, section)
);

CREATE TABLE kb.academic_event (
    event_id        text PRIMARY KEY,                  -- acad_ + sha1(term_alias | kind | activity | audience)[:12]
    term            text NOT NULL,                     -- '2026-27-II'
    term_alias      text NOT NULL,                     -- '2027-EVEN'
    kind            text NOT NULL,                     -- MID_SEM_EXAM, END_SEM_EXAM, BREAK, ADD_DROP, ...
    activity        text NOT NULL CHECK (btrim(activity) <> ''),
    audience        text,                              -- NULL = everyone
    start_date      date NOT NULL,
    end_date        date NOT NULL,
    raw             text NOT NULL DEFAULT '',          -- the line as printed
    quality_flags   jsonb NOT NULL DEFAULT '[]'::jsonb,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    CHECK (end_date >= start_date)
);

CREATE TABLE kb.competitive_exam (
    exam_id             text PRIMARY KEY,
    name                text NOT NULL CHECK (btrim(name) <> ''),
    stage               text NOT NULL DEFAULT 'EXAM',
    registration_open   date,
    registration_close  date,
    exam_date           timestamptz,
    goal_tags           jsonb NOT NULL DEFAULT '[]'::jsonb,   -- matched against the student's goal-profile tags
    prep_lead_days      integer NOT NULL DEFAULT 30 CHECK (prep_lead_days >= 0),
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE INDEX offering_code ON kb.offering (code);
CREATE INDEX offering_term_alias ON kb.offering (term_alias);
CREATE INDEX academic_event_term_kind ON kb.academic_event (term_alias, kind);

SELECT admin.enable_history('kb', t)
FROM unnest(ARRAY['rulebook', 'rule', 'rule_vocabulary', 'offering', 'academic_event', 'competitive_exam']) AS t;

-- chat reads these through its read-only role (D25)
GRANT SELECT ON kb.rulebook, kb.rule, kb.rule_vocabulary, kb.offering, kb.academic_event, kb.competitive_exam
    TO kb_reader;
