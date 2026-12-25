-- 0003: the placement_insights KB partition ("Placement Insights Ingestion Tables, Schema and Use in the Learning
-- Buddy.md"). Loaded from data/seed/placement_insights/*.csv by backend/app/ingest/placement.py.
--
-- role_track is the hub; everything else hangs off track_id by natural key, like the rest of kb. Skills and round
-- types of a track live only in the link tables (the CSV's denormalised columns are checked at load, not stored).
-- Sentences are keyed by text_hash (sha1 of track and sentence, 12 hex) because insight_id shifts when the source
-- is reordered. `text` is read-only in the panel: quote verification depends on it matching the source.
-- Every table keeps history. Additive only.

CREATE TABLE kb.placement_role_family (
    family_id   text PRIMARY KEY,               -- SWE, DAI, PMD, CON, FIN, EEE, CORE, ALL
    family_name text NOT NULL,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.placement_role_track (
    track_id          text PRIMARY KEY,         -- e.g. SWE-02
    family_id         text NOT NULL,
    track_name        text NOT NULL,
    example_roles     text NOT NULL DEFAULT '',                -- verbatim from the source
    example_companies jsonb NOT NULL DEFAULT '[]'::jsonb,
    source_ids        jsonb NOT NULL DEFAULT '[]'::jsonb,      -- citation codes, inherited for shared blocks
    source_status     text NOT NULL CHECK (source_status IN ('direct', 'shared_block', 'missing')),
    recruiting_cycles jsonb NOT NULL DEFAULT '[]'::jsonb,
    goal_profile_ids  jsonb NOT NULL DEFAULT '[]'::jsonb,      -- admin-editable; pending_reference if unknown
    source            text NOT NULL DEFAULT 'placement_cell',  -- partition label shown in citations and the UI
    as_of             text NOT NULL DEFAULT '',
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

-- One sentence of the source per row, so a quote is always a whole row (exact-match verification).
CREATE TABLE kb.placement_track_insight (
    text_hash      text PRIMARY KEY CHECK (text_hash ~ '^[0-9a-f]{12}$'),
    insight_id     text NOT NULL,               -- display id, e.g. SWE-02-003
    track_id       text NOT NULL,
    bullet_index   integer NOT NULL CHECK (bullet_index >= 1),
    bullet_lead    text NOT NULL DEFAULT '',
    kind           text NOT NULL CHECK (kind IN ('interview_evidence', 'prep_advice', 'practice_drill',
                                                 'resource_mention')),
    claim_strength text NOT NULL CHECK (claim_strength IN ('single_account', 'multiple_accounts',
                                                           'synthesised_advice')),
    companies      jsonb NOT NULL DEFAULT '[]'::jsonb,
    text           text NOT NULL CHECK (text <> ''),
    source_ids     jsonb NOT NULL DEFAULT '[]'::jsonb,
    source_status  text NOT NULL CHECK (source_status IN ('direct', 'shared_block', 'missing')),
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.placement_skill_vocab (
    skill_tag   text PRIMARY KEY,
    domain      text NOT NULL,
    label       text NOT NULL,
    skill_kind  text NOT NULL DEFAULT 'course' CHECK (skill_kind IN ('course', 'interview')),  -- interview -> mocks
    kb_skill_id text NOT NULL DEFAULT '',       -- a kb.skill id; '' = not mapped yet (pending_reference)
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.placement_track_skill (
    track_id  text NOT NULL,
    skill_tag text NOT NULL,
    emphasis  text NOT NULL CHECK (emphasis IN ('core', 'supporting')),
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (track_id, skill_tag)
);

CREATE TABLE kb.placement_track_round (
    track_id   text NOT NULL,
    round_type text NOT NULL CHECK (round_type IN ('online_assessment', 'coding_dsa_interview',
        'technical_core_interview', 'implementation_debugging', 'design_round', 'case_interview', 'guesstimate',
        'group_discussion', 'take_home_or_deck', 'portfolio_review', 'dataset_presentation', 'live_demo', 'puzzles',
        'aptitude_test', 'project_or_thesis_deep_dive', 'hr_behavioral')),
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (track_id, round_type)
);

-- Named prep resources. Without url and licence a resource can be named in chat but never placed in a plan.
-- url is shown, never fetched (CLAUDE.md section 2).
CREATE TABLE kb.placement_resource (
    resource_id   text PRIMARY KEY,
    name          text NOT NULL,
    match_text    text NOT NULL,                -- verbatim span in the source
    resource_type text NOT NULL,
    track_id      text NOT NULL,
    url           text NOT NULL DEFAULT '',
    licence       text NOT NULL DEFAULT '',
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

-- Citation codes (opaque). Prefix meaning (P placement, I internship, two digits = year) is assumed.
CREATE TABLE kb.placement_source (
    source_id        text PRIMARY KEY CHECK (source_id ~ '^((P|I)[0-9]{2}|POST)-[0-9]{3}$'),
    prefix           text NOT NULL CHECK (prefix IN ('P', 'I', 'POST')),
    recruiting_cycle text NOT NULL DEFAULT '',
    track_ids        jsonb NOT NULL DEFAULT '[]'::jsonb,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE INDEX placement_role_track_family ON kb.placement_role_track (family_id);
CREATE INDEX placement_track_insight_track ON kb.placement_track_insight (track_id, ord);
CREATE INDEX placement_track_insight_kind ON kb.placement_track_insight (kind);
CREATE INDEX placement_track_insight_companies ON kb.placement_track_insight USING gin (companies);
CREATE INDEX placement_track_skill_tag ON kb.placement_track_skill (skill_tag);
CREATE INDEX placement_track_round_type ON kb.placement_track_round (round_type);

SELECT admin.enable_history('kb', t) FROM unnest(ARRAY['placement_role_family', 'placement_role_track',
    'placement_track_insight', 'placement_skill_vocab', 'placement_track_skill', 'placement_track_round',
    'placement_resource', 'placement_source']) AS t;
