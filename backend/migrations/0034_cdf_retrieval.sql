-- 0034: fused material search, the memory index outbox, and tombstones for forgotten memories (D110).
--
--   kb.v_material                 derived (materialized view): one row per NPTEL lecture that has a real summary,
--                                 with a weighted tsvector (title A, key concepts B, summary C, course title D) and a
--                                 lower-cased title + concepts string for trigram typo rescue. Chat's material search
--                                 reads it as kb_reader. Refresh after an NPTEL ingest:
--                                 REFRESH MATERIALIZED VIEW CONCURRENTLY kb.v_material
--                                 (python -m backend.app.ingest.material_index does it).
--   orchestrator.index_outbox     work queue: a semantic fact or episode whose vector must be (re)computed. Written by
--                                 the store when the memory is saved, drained in batches by the orchestrator's index
--                                 worker, so no embedding call runs inside a chat turn. One row per owner: a second
--                                 save before the drain coalesces into the same row (the worker always embeds the
--                                 current text, so only the latest state is indexed).
--   orchestrator.suppressed_memory tombstones: hashes (never the text) of memories the student forgot or rejected, so
--                                 a replayed turn, nightly reflection or re-extraction cannot write them back.
--
-- Vectors stay real[] compared in code: the pinned image has no pgvector (R-D3). Moving the vector leg into Postgres
-- needs an image with the extension; orchestrator/retrieval/fusion.py keeps that leg behind one function for it.

CREATE MATERIALIZED VIEW IF NOT EXISTS kb.v_material AS
WITH l AS (
    SELECT l.course_id, l.lecture_number, l.title, l.summary, l.video_url, l.duration_s, l.source_type,
           l.source_url, l.ingest_run_id, l.as_of_semester,
           coalesce((SELECT string_agg(x, '; ')
                     FROM jsonb_array_elements_text(CASE WHEN jsonb_typeof(l.key_concepts) = 'array'
                                                         THEN l.key_concepts ELSE '[]'::jsonb END) x), '') AS concepts
    FROM kb.nptel_lecture l
    WHERE l.invalid_at IS NULL AND coalesce(l.summary_quality, 'ok') <> 'placeholder'
)
SELECT l.course_id || '#' || l.lecture_number AS material_id,
       l.course_id, l.lecture_number, l.title, c.title AS course_title, c.department, l.summary,
       l.concepts AS key_concepts, l.video_url, l.duration_s, l.source_type, l.source_url, l.ingest_run_id,
       l.as_of_semester,
       setweight(to_tsvector('english', coalesce(l.title, '')), 'A') ||
       setweight(to_tsvector('english', l.concepts), 'B') ||
       setweight(to_tsvector('english', coalesce(l.summary, '')), 'C') ||
       setweight(to_tsvector('english', coalesce(c.title, '')), 'D') AS tsv,
       lower(coalesce(l.title, '') || ' ' || l.concepts) AS search_text
FROM l
LEFT JOIN kb.nptel_course c ON c.course_id = l.course_id AND c.invalid_at IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS v_material_id ON kb.v_material (material_id);
CREATE INDEX IF NOT EXISTS v_material_tsv ON kb.v_material USING gin (tsv);
CREATE INDEX IF NOT EXISTS v_material_trgm ON kb.v_material USING gin (search_text gin_trgm_ops);
CREATE INDEX IF NOT EXISTS v_material_course ON kb.v_material (course_id, lecture_number);

GRANT SELECT ON kb.v_material TO kb_reader;
GRANT SELECT ON kb.nptel_embedding TO kb_reader;      -- the vector leg reads lecture vectors
GRANT SELECT ON kb.nptel_topic_link TO kb_reader;     -- the structured and graph legs follow topic links

CREATE TABLE IF NOT EXISTS orchestrator.index_outbox (
    owner_kind   text NOT NULL CHECK (owner_kind IN ('fact', 'episode')),
    owner_id     text NOT NULL,
    student_id   text NOT NULL REFERENCES student.student ON UPDATE CASCADE ON DELETE CASCADE,
    enqueued_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    available_at timestamptz NOT NULL DEFAULT clock_timestamp(),  -- a claimed row is leased until this time
    attempts     integer NOT NULL DEFAULT 0,
    last_error   text,
    PRIMARY KEY (owner_kind, owner_id)
);
CREATE INDEX IF NOT EXISTS index_outbox_due ON orchestrator.index_outbox (available_at);

CREATE TABLE IF NOT EXISTS orchestrator.suppressed_memory (
    student_id  text NOT NULL REFERENCES student.student ON UPDATE CASCADE ON DELETE CASCADE,
    key_hash    text NOT NULL,                       -- sha256 of a normalised text, or of turn id + quote
    reason      text NOT NULL CHECK (reason IN ('FORGOTTEN', 'REJECTED')),
    created_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (student_id, key_hash)
);
