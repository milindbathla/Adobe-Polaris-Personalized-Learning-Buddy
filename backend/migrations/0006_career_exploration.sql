-- 0006: the career exploration map (interest / ambition / campus role -> career), used by onboarding only.
-- Loaded by backend/app/ingest/careers.py; decisions in docs/DECISIONS.md D24.
--
--   career            one row per canonical career. Titles that differ only by a level word ("intern", "trainee",
--                     ...) are grouped by the LLM build step into one career; the grouping is seed data
--                     (data/seed/career_exploration/career_matches.json), so the load itself calls no model.
--   career_signal     one row per source row: what a student says or does ("Want to ...", a hobby plus how they
--                     engage with it, a campus role plus what they did in it) and the career it points to. The text
--                     is kept whole, not split into cue and behaviour: onboarding matches it by similarity.
--   career_embedding  derived: one vector per (owner, model), filled after the load through LiteLLM. Kept apart from
--                     the source rows so a backfill or a model change never versions a fact, and a re-load of the
--                     same file stays a zero-change run. real[] and cosine in code: the pinned image has no
--                     pgvector and about 1,100 vectors need no index. No history (it is recomputed, not edited).
--
-- Not linked to goal profiles, placement tracks or skills (onboarding only). Additive only.

CREATE TABLE kb.career (
    career_id          text PRIMARY KEY,         -- "car_<slug of canonical name>", fixed once issued
    name               text NOT NULL CHECK (btrim(name) <> ''),
    base_role          text NOT NULL DEFAULT '', -- the title without its level word
    levels             jsonb NOT NULL DEFAULT '[]'::jsonb,  -- level of each grouped title: intern, trainee, ...
    aliases            jsonb NOT NULL DEFAULT '[]'::jsonb,  -- every source title grouped into this career
    description        text NOT NULL DEFAULT '', -- one per career: "Sample day" first, else the PoR "Typical work"
    description_source text NOT NULL DEFAULT '' CHECK (description_source IN ('', 'career_lookup', 'campus_pors')),
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,   -- extra.alt_descriptions
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.career_signal (
    signal_id    text PRIMARY KEY,               -- "sig_" + sha1(kind|normalised text)[:12]
    kind         text NOT NULL CHECK (kind IN ('ambition', 'interest', 'por')),
    text         text NOT NULL CHECK (btrim(text) <> ''),   -- the source cell, whitespace collapsed
    stated_title text NOT NULL,                  -- the career title exactly as the source row gives it
    career_id    text NOT NULL,                  -- natural key into kb.career
    source_sheet text NOT NULL DEFAULT '',
    source_row   integer,                        -- provenance only, never part of the key
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.career_embedding (
    owner_kind  text NOT NULL CHECK (owner_kind IN ('career', 'signal')),
    owner_id    text NOT NULL,                   -- a career_id or a signal_id
    model       text NOT NULL,                   -- the LiteLLM model id that produced the vector
    text_hash   text NOT NULL,                   -- sha256 of the embedded text; a mismatch means re-embed
    dims        integer NOT NULL CHECK (dims > 0),
    vector      real[] NOT NULL CHECK (cardinality(vector) = dims),
    embedded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_kind, owner_id, model)
);

CREATE INDEX career_signal_career ON kb.career_signal (career_id);
CREATE INDEX career_signal_kind ON kb.career_signal (kind);

SELECT admin.enable_history('kb', t) FROM unnest(ARRAY['career', 'career_signal']) AS t;
