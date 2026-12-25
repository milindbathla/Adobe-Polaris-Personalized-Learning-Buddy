-- 0015: onboarding (onboarding/DESIGN.md, decision D34).
--
-- Schema `onboarding` holds the onboarding workflow: sessions, answers, upload extractions, evidence claims, audit
-- rows and outgoing events. Durable student facts are not written here: they go to student.* through the
-- recommender's store interface at commit.
--
-- kb.concept / kb.concept_neighbor are derived (rebuilt by `python -m onboarding index` from vectors already stored
-- in Postgres, no model call). kb.concept_match() and kb.concept_mentions() do all onboarding similarity in SQL, so
-- onboarding never calls an embedding model or any other network service.
-- Additive only.

CREATE SCHEMA IF NOT EXISTS onboarding;

-- ---------------------------------------------------------------- workflow
CREATE TABLE onboarding.session (
    session_id   text PRIMARY KEY,
    student_id   text,                           -- set when the student record exists (at commit, or given)
    status       text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'committed', 'abandoned')),
    current_step text NOT NULL DEFAULT 'consent',
    consent      jsonb NOT NULL DEFAULT '{}'::jsonb,   -- {"uploads": true|false, "at": ...}
    state        jsonb NOT NULL DEFAULT '{}'::jsonb,   -- flow state + the assess.v1 document
    synthetic    boolean NOT NULL DEFAULT true CHECK (synthetic),
    created_at   timestamptz NOT NULL,
    updated_at   timestamptz NOT NULL,
    origin text NOT NULL DEFAULT 'onboarding', extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);
CREATE INDEX onboarding_session_student ON onboarding.session (student_id);

-- One row per answer. Editing an answer sets invalid_at on the old row and inserts a new one (bi-temporal).
CREATE TABLE onboarding.answer (
    answer_id       bigserial PRIMARY KEY,
    session_id      text NOT NULL REFERENCES onboarding.session ON UPDATE CASCADE,
    question_id     text NOT NULL,
    selected        jsonb NOT NULL DEFAULT '[]'::jsonb,  -- option values (radio: one, checkbox: many)
    other_text      text,                            -- the "Other" free text, verbatim (untrusted data)
    value           jsonb,                           -- text / number / scale values
    flags           jsonb NOT NULL DEFAULT '[]'::jsonb,  -- none | not_sure | skipped
    resolved        jsonb NOT NULL DEFAULT '{}'::jsonb,  -- what the free text resolved to (concept matches)
    idempotency_key text NOT NULL UNIQUE,
    answered_at     timestamptz NOT NULL,
    invalid_at      timestamptz
);
CREATE INDEX onboarding_answer_live ON onboarding.answer (session_id, question_id) WHERE invalid_at IS NULL;

-- The raw file and its raw text are never stored: only the hash and the redacted, structured extraction.
CREATE TABLE onboarding.upload (
    upload_id    text PRIMARY KEY,
    session_id   text NOT NULL REFERENCES onboarding.session ON UPDATE CASCADE,
    kind         text NOT NULL CHECK (kind IN ('gradesheet', 'resume', 'other')),
    file_sha256  text NOT NULL,
    file_ext     text NOT NULL DEFAULT '',
    byte_size    integer NOT NULL CHECK (byte_size >= 0),
    status       text NOT NULL CHECK (status IN ('extracted', 'unreadable', 'confirmed', 'rejected')),
    extraction   jsonb NOT NULL DEFAULT '{}'::jsonb,
    redactions   jsonb NOT NULL DEFAULT '{}'::jsonb,  -- counts of what was discarded, by type
    created_at   timestamptz NOT NULL,
    invalid_at   timestamptz,
    UNIQUE (session_id, kind, file_sha256)
);

CREATE TABLE onboarding.evidence_claim (
    claim_id           text PRIMARY KEY,             -- deterministic: session + source + skill
    session_id         text NOT NULL REFERENCES onboarding.session ON UPDATE CASCADE,
    skill_id           text NOT NULL,                -- engine skill id, by natural key
    branch             text NOT NULL DEFAULT '',     -- B1..B6 (skill file section 4)
    source_kind        text NOT NULL CHECK (source_kind IN ('grade', 'resume_skill', 'resume_project',
                           'internship', 'por', 'activity', 'self_report', 'diagnostic')),
    label              text NOT NULL CHECK (label IN ('unknown', 'self_declared', 'backed', 'verified')),
    score              double precision CHECK (score IS NULL OR score BETWEEN 0 AND 100),
    self_confidence    double precision CHECK (self_confidence IS NULL OR self_confidence BETWEEN 0 AND 1),
    source_ref         text NOT NULL,                -- course code, upload id + item, question id, item id
    independence_group text NOT NULL,                -- one transcript row / project / quiz item counts once
    detail             jsonb NOT NULL DEFAULT '{}'::jsonb,
    evidence_strength  text NOT NULL CHECK (evidence_strength IN ('assessed', 'graded', 'self_declared')),
    source_type        text NOT NULL DEFAULT 'synthetic',
    created_at         timestamptz NOT NULL,
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);
CREATE INDEX onboarding_claim_session ON onboarding.evidence_claim (session_id, skill_id);

CREATE TABLE onboarding.audit (
    audit_id      bigserial PRIMARY KEY,
    session_id    text NOT NULL,
    actor         text NOT NULL,                 -- student | onboarding
    command       text NOT NULL,
    decision_rule text NOT NULL DEFAULT '',
    diff          jsonb NOT NULL DEFAULT '{}'::jsonb,
    outcome       text NOT NULL,
    created_at    timestamptz NOT NULL
);

-- Outgoing domain events (CLAUDE.md section 5). The bus worker that delivers them is not built yet.
CREATE TABLE onboarding.event (
    event_id        bigserial PRIMARY KEY,
    topic           text NOT NULL CHECK (topic IN ('profile.changed', 'goal.changed', 'preferences.changed',
                        'evidence.recorded', 'onboarding.completed')),
    student_id      text NOT NULL,
    session_id      text NOT NULL,
    payload         jsonb NOT NULL DEFAULT '{}'::jsonb,
    idempotency_key text NOT NULL UNIQUE,
    created_at      timestamptz NOT NULL,
    delivered_at    timestamptz
);

SELECT admin.enable_history('onboarding', t) FROM unnest(ARRAY['session', 'evidence_claim']) AS t;

-- ---------------------------------------------------------------- derived similarity index (no history)
CREATE TABLE kb.concept (
    concept_ref    text PRIMARY KEY,             -- "<kind>:<id>"
    kind           text NOT NULL CHECK (kind IN ('goal', 'track', 'career', 'signal', 'skill', 'course', 'topic',
                       'research_area', 'nptel_course')),
    engine_id      text NOT NULL,                -- the id the owning table / engine uses
    label          text NOT NULL,
    body           text NOT NULL DEFAULT '',     -- longer text matched by full text (signal sentence, description)
    aliases        text[] NOT NULL DEFAULT '{}',
    norm_label     text NOT NULL,                -- lower-case, punctuation to spaces, padded: ' data science '
    norm_aliases   text[] NOT NULL DEFAULT '{}',
    tsv            tsvector NOT NULL,            -- label + aliases (weight A) + body (weight B), english stemming
    label_lexemes  text[] NOT NULL DEFAULT '{}', -- stemmed label words without stopwords ('{}': cannot anchor)
    detail         jsonb NOT NULL DEFAULT '{}'::jsonb,
    model          text,                         -- embedding model the stored vector came from (null: none)
    has_vector     boolean NOT NULL DEFAULT false,
    built_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX concept_kind ON kb.concept (kind);
CREATE INDEX concept_tsv ON kb.concept USING gin (tsv);
CREATE INDEX concept_label_trgm ON kb.concept USING gin (norm_label gin_trgm_ops);

-- Document frequency of every lexeme over kb.concept.tsv: a rare word ("chess") anchors more than a common one
-- ("engineer").
CREATE TABLE kb.concept_lexeme (
    lexeme text PRIMARY KEY,
    df     integer NOT NULL CHECK (df > 0)
);

-- sim is the calibrated score the matcher uses: vector edges rescale the raw cosine from [sim_lo, sim_hi] to [0, 1]
-- (raw cosines of this model sit in a narrow band); curated edges carry their own weight. raw_sim keeps the cosine.
CREATE TABLE kb.concept_neighbor (
    src_ref  text NOT NULL,
    dst_ref  text NOT NULL,
    dst_kind text NOT NULL,
    sim      real NOT NULL CHECK (sim BETWEEN 0 AND 1),
    raw_sim  real,
    source   text NOT NULL DEFAULT 'vector' CHECK (source IN ('vector', 'curated')),
    PRIMARY KEY (src_ref, dst_ref)
);
CREATE INDEX concept_neighbor_src_kind ON kb.concept_neighbor (src_ref, dst_kind);

-- Text normalisation shared by the index build and the matchers.
CREATE OR REPLACE FUNCTION kb.concept_norm(t text) RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT ' ' || btrim(regexp_replace(lower(coalesce(t, '')), '[^a-z0-9+#]+', ' ', 'g')) || ' '
$$;

-- Free text -> ranked concepts of the requested kinds.
--   1. Anchors (lexical). For each concept sharing a word with the query:
--        q_cov = idf mass of the query words the concept contains / idf mass of all query words
--        l_cov = idf mass of the concept's label words found in the query / idf mass of its label words
--        a     = q_cov x (0.6 + 0.4 x l_cov); or 0.95 for an alias phrase found in the query; or 0.8 x strict (whole-word)
--                trigram similarity for a misspelt label sharing no word with the query. Kept absolute (0-1).
--   2. Expansion over kb.concept_neighbor: score = max(a x sim) + hit_bonus x (other anchors reaching it).
-- `via` lists the anchors that reached each result, so the caller can explain the match.
CREATE OR REPLACE FUNCTION kb.concept_match(
    q text, kinds text[], top_n integer DEFAULT 10, anchor_n integer DEFAULT 12, anchor_min real DEFAULT 0.15,
    trgm_min real DEFAULT 0.6, hit_bonus real DEFAULT 0.03, max_bonus_hits integer DEFAULT 3,
    anchor_kinds text[] DEFAULT NULL)
RETURNS TABLE (concept_ref text, kind text, engine_id text, label text, score real, via jsonb)
LANGUAGE sql STABLE AS $$
WITH n AS (SELECT greatest(count(*), 1)::float AS docs FROM kb.concept),
ql AS (
    SELECT DISTINCT t.lexeme FROM unnest(to_tsvector('english', coalesce(q, ''))) t
), qi AS (
    SELECT ql.lexeme, ln(n.docs / coalesce(d.df, 1)::float) + 0.1 AS idf, quote_literal(ql.lexeme)::tsquery AS tq
      FROM ql CROSS JOIN n LEFT JOIN kb.concept_lexeme d ON d.lexeme = ql.lexeme
), qtot AS (SELECT sum(idf) AS s FROM qi),
qn AS (SELECT kb.concept_norm(q) AS nq),
cand AS (
    SELECT c.concept_ref, c.kind, c.label, c.label_lexemes, c.norm_label, c.norm_aliases, c.tsv
      FROM kb.concept c
     WHERE (anchor_kinds IS NULL OR c.kind = ANY(anchor_kinds))
       AND (EXISTS (SELECT 1 FROM qi WHERE c.tsv @@ qi.tq)
            OR (length(btrim(c.norm_label)) >= 4 AND cardinality(c.label_lexemes) > 0
                AND strict_word_similarity(btrim(c.norm_label), (SELECT nq FROM qn)) >= trgm_min))
), raw AS (
    SELECT x.concept_ref, x.kind, x.label,
           greatest(
               coalesce((SELECT sum(qi.idf) FROM qi WHERE x.tsv @@ qi.tq), 0) / nullif((SELECT s FROM qtot), 0)
               * (0.6 + 0.4 * coalesce(
                    (SELECT sum(qi.idf) FROM qi WHERE qi.lexeme = ANY(x.label_lexemes))
                    / nullif((SELECT sum(ln(n.docs / coalesce(d.df, 1)::float) + 0.1)
                                FROM unnest(x.label_lexemes) l(lex) CROSS JOIN n
                                LEFT JOIN kb.concept_lexeme d ON d.lexeme = l.lex), 0), 0))
               * CASE WHEN cardinality(x.label_lexemes) = 0 THEN 0.3 ELSE 1 END,
               CASE WHEN EXISTS (SELECT 1 FROM unnest(x.norm_aliases) a, qn
                                 WHERE length(btrim(a)) >= 2 AND position(a IN qn.nq) > 0) THEN 0.95 ELSE 0 END,
               -- typo rescue only: a label sharing no word with the query ("machne lerning")
               CASE WHEN length(btrim(x.norm_label)) >= 4 AND cardinality(x.label_lexemes) > 0
                         AND NOT EXISTS (SELECT 1 FROM qi WHERE x.tsv @@ qi.tq)
                    THEN (SELECT CASE WHEN strict_word_similarity(btrim(x.norm_label), qn.nq) >= trgm_min
                                      THEN 0.8 * strict_word_similarity(btrim(x.norm_label), qn.nq) ELSE 0 END FROM qn)
                    ELSE 0 END
           )::real AS a
      FROM cand x
), anchors AS (
    -- absolute, not scaled to the best anchor: a query whose specific words match nothing stays a weak match
    SELECT r.concept_ref, r.kind, r.label, least(r.a, 1)::real AS a
      FROM raw r WHERE r.a > 0
     ORDER BY r.a DESC, r.concept_ref
     LIMIT anchor_n
), reach AS (
    SELECT a.concept_ref AS anchor_ref, a.label AS anchor_label, a.a, a.concept_ref AS dst_ref, 1.0::real AS sim
      FROM anchors a WHERE a.kind = ANY(kinds) AND a.a >= anchor_min
    UNION ALL
    SELECT a.concept_ref, a.label, a.a, nb.dst_ref, nb.sim
      FROM anchors a JOIN kb.concept_neighbor nb ON nb.src_ref = a.concept_ref AND nb.dst_kind = ANY(kinds)
     WHERE a.a >= anchor_min
), per_dst AS (
    SELECT r.dst_ref,
           max(r.a * r.sim) AS best,
           count(DISTINCT r.anchor_ref) AS hits,
           jsonb_agg(jsonb_build_object('anchor', r.anchor_ref, 'anchor_label', r.anchor_label,
                                        'anchor_score', round(r.a::numeric, 4), 'sim', round(r.sim::numeric, 4))
                     ORDER BY r.a * r.sim DESC) AS via
      FROM reach r GROUP BY r.dst_ref
)
SELECT c.concept_ref, c.kind, c.engine_id, c.label,
       (p.best + hit_bonus * least(p.hits - 1, max_bonus_hits))::real AS score,
       (SELECT jsonb_agg(v) FROM (SELECT v FROM jsonb_array_elements(p.via) v LIMIT 3) x) AS via
  FROM per_dst p JOIN kb.concept c ON c.concept_ref = p.dst_ref
 WHERE p.best > 0
 ORDER BY score DESC, c.concept_ref
 LIMIT top_n
$$;

-- Concepts whose whole label or alias occurs in the text as a phrase (resume skill lines, PORs). No fuzzing:
-- a resume claim maps only to what it literally names. Labels made only of stopwords never match.
CREATE OR REPLACE FUNCTION kb.concept_mentions(t text, kinds text[], min_len integer DEFAULT 3)
RETURNS TABLE (concept_ref text, kind text, engine_id text, label text, matched text)
LANGUAGE sql STABLE AS $$
WITH n AS (SELECT kb.concept_norm(t) AS nt)
SELECT c.concept_ref, c.kind, c.engine_id, c.label,
       CASE WHEN length(btrim(c.norm_label)) >= min_len AND position(c.norm_label IN n.nt) > 0 THEN btrim(c.norm_label)
            ELSE (SELECT btrim(a) FROM unnest(c.norm_aliases) a
                   WHERE length(btrim(a)) >= 1 AND position(a IN n.nt) > 0 ORDER BY length(a) DESC LIMIT 1) END
  FROM kb.concept c, n
 WHERE c.kind = ANY(kinds)
   AND ((cardinality(c.label_lexemes) > 0 AND length(btrim(c.norm_label)) >= min_len
         AND position(c.norm_label IN n.nt) > 0)
        OR EXISTS (SELECT 1 FROM unnest(c.norm_aliases) a WHERE length(btrim(a)) >= 1 AND position(a IN n.nt) > 0))
 ORDER BY c.concept_ref
$$;

-- JIT compilation cost ~1.2 s per call against ~0.1 s of execution (measured on the dev database).
ALTER FUNCTION kb.concept_match(text, text[], integer, integer, real, real, real, integer, text[]) SET jit = off;
ALTER FUNCTION kb.concept_mentions(text, text[], integer) SET jit = off;

GRANT SELECT ON kb.concept, kb.concept_neighbor, kb.concept_lexeme TO kb_reader;
GRANT EXECUTE ON FUNCTION kb.concept_norm(text), kb.concept_match(text, text[], integer, integer, real, real, real,
    integer, text[]), kb.concept_mentions(text, text[], integer) TO kb_reader;
