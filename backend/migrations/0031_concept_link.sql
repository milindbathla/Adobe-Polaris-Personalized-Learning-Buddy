-- 0031 concept crosswalk (D92, layer 1 of the table-selection plan): one derived table that says which KB entities
-- are about the same thing, across tables that share no id. A skill, the topics that teach it, the courses that
-- build it, the resources and practice items about it, and the placement tracks that name it.
--
--   method  'explicit'  an id link that already exists in the KB (course skill map, topic owner and teaches,
--                       resource covers, practice topic_ids / skills_evaluated)
--           'name'      the normalised name of one appears whole in the other's name ("mass transfer" in an
--                       NPTEL lecture title); this is how sk_mass_transfer reaches lectures it has no id link to
--           'vector'    stored embeddings (kb.entity_embedding) at or above the configured floor; skipped when
--                       there are no vectors, so a fresh seed builds with no network call
--
-- Both directions are stored, so a reader only filters on src_ref. Refs are kb.entity_search refs (grouped skills and
-- topics use the group's ref), plus 'practice:<item_id>' for practice items, which are not in the chat index.
-- Derived and rebuilt by make reset / make concept-links, so no history table and no change-outbox trigger.

CREATE TABLE IF NOT EXISTS kb.concept_link (
    src_ref   text NOT NULL,
    dst_ref   text NOT NULL,
    src_type  text NOT NULL,
    dst_type  text NOT NULL,
    method    text NOT NULL CHECK (method IN ('explicit', 'name', 'vector')),
    score     real NOT NULL CHECK (score >= 0 AND score <= 1),
    built_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (src_ref, dst_ref),
    CHECK (src_ref <> dst_ref)
);
CREATE INDEX IF NOT EXISTS concept_link_src_type ON kb.concept_link (src_ref, dst_type);

GRANT SELECT ON kb.concept_link TO kb_reader;
-- the RULE plan's programme_total tool reads the programme's credit total (layer 3)
GRANT SELECT ON kb.programme TO kb_reader;
