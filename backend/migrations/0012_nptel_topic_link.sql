-- 0012: which NPTEL lectures cover which engine-KB topic, so the recommender can schedule real lectures (G3 media
-- units) instead of only the handful of demo items in kb.resource. Decision D30.
--
--   nptel_topic_link  derived: built offline by backend/app/ingest/nptel_topics.py from vectors already stored
--                     (kb.nptel_embedding for lectures, kb.entity_embedding for topics; same embedding model). No
--                     network at build or read time. topic_id is an engine topic (kb.topic) or a workbook topic
--                     (kb.workbook_topic) id, stored by natural key (a pending reference when the topic is gone;
--                     the reader drops it). Rebuilt wholesale, so no history, like the embedding tables.
-- Additive only.

CREATE TABLE kb.nptel_topic_link (
    course_id       text NOT NULL,
    lecture_number  integer NOT NULL CHECK (lecture_number > 0),
    topic_id        text NOT NULL,
    score           double precision NOT NULL CHECK (score BETWEEN -1 AND 1),
    rank            integer NOT NULL CHECK (rank > 0),   -- 1 = the topic's best lecture
    method          text NOT NULL DEFAULT 'embedding',
    model           text NOT NULL,
    built_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (course_id, lecture_number, topic_id)
);

CREATE INDEX nptel_topic_link_topic ON kb.nptel_topic_link (topic_id, rank);

-- the recommender reads it like the rest of the KB; chat may cite it too
GRANT SELECT ON kb.nptel_topic_link TO kb_reader;
