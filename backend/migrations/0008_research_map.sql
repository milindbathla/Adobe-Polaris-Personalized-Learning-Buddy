-- 0008: the faculty research interest map (who works on what), searched by similarity on a student's interests.
-- Loaded by backend/app/ingest/research_map.py; decisions in docs/DECISIONS.md D26.
--
--   academic_unit     the 27 units of the source coverage sheet (two of them, cross-department programmes, have
--                     members only through a second affiliation). The source's counts are kept in extra.source_counts
--                     for a check at ingest; the live counts come from v_unit_coverage, so they cannot go stale.
--   faculty           one row per faculty member kept (visiting, emeritus, on-leave, unverified and former entries,
--                     and those without research topics, are skipped by config). Key "fac_<source number>".
--                     Personal data (name, other names, email, profile and research URLs) is stored for now by user
--                     decision and listed in data/seed/research_map/sources.json pii_columns for masking later.
--   faculty_interest  one row per (faculty, interest label). The theme sits here, not on the label: the same label
--                     carries different themes for different faculty (by department).
--   faculty_embedding derived: one vector per (owner, model), owners are interest labels (by key) and faculty topic
--                     text. No history, like kb.career_embedding (D24).
-- Additive only.

CREATE TABLE kb.academic_unit (
    unit_code         text PRIMARY KEY,          -- source code, e.g. "ME"
    name              text NOT NULL CHECK (btrim(name) <> ''),
    grouping          text NOT NULL DEFAULT '',
    research_areas    jsonb NOT NULL DEFAULT '[]'::jsonb,
    roster_url        text NOT NULL DEFAULT '',
    research_page_url text NOT NULL DEFAULT '',
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,   -- extra.source_counts
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.faculty (
    faculty_id          text PRIMARY KEY,        -- "fac_<source number>"
    name                text NOT NULL CHECK (btrim(name) <> ''),           -- pii
    other_names         text NOT NULL DEFAULT '',                         -- pii, as listed
    unit_code           text NOT NULL,           -- home unit, natural key into academic_unit
    also_listed         jsonb NOT NULL DEFAULT '[]'::jsonb,   -- other unit codes
    title               text NOT NULL DEFAULT '',
    appointment         text NOT NULL CHECK (appointment IN ('regular_joint', 'adjunct', 'professor_of_practice',
                            'research_faculty', 'visiting', 'emeritus', 'on_leave', 'to_verify', 'former_check')),
    contact_guidance    text NOT NULL CHECK (contact_guidance IN ('shortlist', 'confirm_appointment', 'verify_topics',
                            'check_affiliation', 'confirm_mentoring')),
    research_evidence   text NOT NULL CHECK (research_evidence IN ('published', 'unavailable', 'research_group',
                            'publication_derived', 'other_profile')),
    research_topics     jsonb NOT NULL DEFAULT '[]'::jsonb,   -- the research interests, split
    research_text       text NOT NULL DEFAULT '',             -- the research interests as listed
    email               text NOT NULL DEFAULT '',             -- pii
    profile_url         text NOT NULL DEFAULT '',             -- pii
    research_source_url text NOT NULL DEFAULT '',             -- pii
    roster_url          text NOT NULL DEFAULT '',             -- the unit's roster page
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.faculty_interest (
    faculty_id          text NOT NULL,
    interest_key        text NOT NULL,           -- slug of the label; the same key across faculty
    label               text NOT NULL CHECK (btrim(label) <> ''),
    research_match      text NOT NULL DEFAULT '', -- the faculty's own phrase the label came from
    theme               text NOT NULL DEFAULT '',
    evidence_type       text NOT NULL CHECK (evidence_type IN ('faculty_profile', 'department_roster',
                            'institutional_profile', 'research_site', 'research_profile', 'department_group',
                            'publication_derived', 'research_statement')),
    research_source_url text NOT NULL DEFAULT '', -- pii
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (faculty_id, interest_key)
);

CREATE TABLE kb.faculty_embedding (
    owner_kind  text NOT NULL CHECK (owner_kind IN ('interest', 'faculty')),
    owner_id    text NOT NULL,                   -- an interest_key or a faculty_id
    model       text NOT NULL,
    text_hash   text NOT NULL,
    dims        integer NOT NULL CHECK (dims > 0),
    vector      real[] NOT NULL CHECK (cardinality(vector) = dims),
    embedded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_kind, owner_id, model)
);

CREATE INDEX faculty_unit ON kb.faculty (unit_code);
CREATE INDEX faculty_interest_key ON kb.faculty_interest (interest_key);

SELECT admin.enable_history('kb', t) FROM unnest(ARRAY['academic_unit', 'faculty', 'faculty_interest']) AS t;

-- Live coverage per unit (read-only): counted from the stored faculty, a member counted once per unit, the
-- cross-department programmes through also_listed. source_* are the source sheet's own numbers, for comparison.
CREATE VIEW kb.v_unit_coverage AS
SELECT u.unit_code, u.name, u.grouping,
       (SELECT count(*) FROM kb.faculty f WHERE f.invalid_at IS NULL AND f.unit_code = u.unit_code) AS primary_faculty,
       (SELECT count(*) FROM kb.faculty f WHERE f.invalid_at IS NULL
          AND (f.unit_code = u.unit_code OR f.also_listed ? u.unit_code)) AS listed_affiliations,
       (SELECT count(*) FROM kb.faculty f WHERE f.invalid_at IS NULL
          AND (f.unit_code = u.unit_code OR f.also_listed ? u.unit_code)
          AND jsonb_array_length(f.research_topics) > 0) AS affiliations_with_research,
       (SELECT count(*) FROM kb.faculty f WHERE f.invalid_at IS NULL
          AND (f.unit_code = u.unit_code OR f.also_listed ? u.unit_code)
          AND jsonb_array_length(f.research_topics) = 0) AS research_gaps,
       (u.extra -> 'source_counts' ->> 'primary_faculty')::int AS source_primary_faculty,
       (u.extra -> 'source_counts' ->> 'listed_affiliations')::int AS source_listed_affiliations,
       (u.extra -> 'source_counts' ->> 'research_gaps')::int AS source_research_gaps
  FROM kb.academic_unit u WHERE u.invalid_at IS NULL;
