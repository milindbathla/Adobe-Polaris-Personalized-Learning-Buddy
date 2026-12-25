-- 0030 hybrid search: the vectors and keyword columns that let lexical lookups also rank by meaning (D-HS1).
--
--   kb.entity_search.tsv_en   stemmed keyword column ("revising" meets "revision"); tsv ('simple') stays for codes.
--   kb.text_embedding         derived: one vector per (owner_kind, owner_id, model) for KB text that is not an
--                             entity a student names: academic rules ('rule') and bank questions ('question').
--                             Kept out of kb.entity_search so an untyped mention never resolves to a rule's prose.
--   orchestrator.memory_embedding
--                             derived: one vector per semantic fact or episode per model. Readers must compare
--                             text_hash with the current text, so a fact forgotten after the last embed pass is
--                             never matched by its old vector; the pass also deletes those rows. Forget-all
--                             deletes the student and cascades here.
--
-- Same shape as kb.entity_embedding: real[] compared in code, because the pinned image has no pgvector (R-D3).
-- Derived and recomputed, so no history tables and no change-outbox triggers.

ALTER TABLE kb.entity_search ADD COLUMN IF NOT EXISTS tsv_en tsvector;
CREATE INDEX IF NOT EXISTS entity_search_tsv_en ON kb.entity_search USING gin (tsv_en);

CREATE TABLE IF NOT EXISTS kb.text_embedding (
    owner_kind  text NOT NULL CHECK (owner_kind IN ('rule', 'question')),
    owner_id    text NOT NULL,
    model       text NOT NULL,                   -- the LiteLLM model id that produced the vector
    text_hash   text NOT NULL,                   -- sha256 of the embedded text; a mismatch means re-embed
    dims        integer NOT NULL CHECK (dims > 0),
    vector      real[] NOT NULL CHECK (cardinality(vector) = dims),
    embedded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_kind, owner_id, model)
);

ALTER TABLE orchestrator.semantic_fact ADD COLUMN IF NOT EXISTS tsv tsvector
    GENERATED ALWAYS AS (to_tsvector('english', text)) STORED;
CREATE INDEX IF NOT EXISTS semantic_fact_trgm ON orchestrator.semantic_fact USING gin (text gin_trgm_ops);
CREATE INDEX IF NOT EXISTS semantic_fact_tsv ON orchestrator.semantic_fact USING gin (tsv);

CREATE TABLE IF NOT EXISTS orchestrator.memory_embedding (
    student_id  text NOT NULL REFERENCES student.student ON UPDATE CASCADE ON DELETE CASCADE,
    owner_kind  text NOT NULL CHECK (owner_kind IN ('fact', 'episode')),
    owner_id    text NOT NULL,
    model       text NOT NULL,
    text_hash   text NOT NULL,
    dims        integer NOT NULL CHECK (dims > 0),
    vector      real[] NOT NULL CHECK (cardinality(vector) = dims),
    embedded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_kind, owner_id, model)
);
CREATE INDEX IF NOT EXISTS memory_embedding_student ON orchestrator.memory_embedding (student_id, model);

GRANT SELECT ON kb.text_embedding TO kb_reader;
