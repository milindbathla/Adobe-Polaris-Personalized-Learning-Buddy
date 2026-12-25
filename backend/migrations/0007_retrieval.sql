-- 0007: the chat retrieval layer ("Learning Buddy Retrieval Build Plan.md", slice R0; decisions R-D1 to R-D6).
--
--   Read-only views over the ingested tables. Chat reads only these views (and the derived search tables), as the
--   NOLOGIN role kb_reader, so ingestion can change base tables without breaking chat, and the chat path can never
--   write. Every view keeps live rows only (invalid_at IS NULL) and carries the provenance columns a fact card cites.
--
--   kb.entity_search / kb.entity_embedding are derived (rebuilt by backend/app/ingest/search_index.py from the views),
--   so they have no history, like kb.career_embedding (D24). Vectors are real[] compared in code: the pinned image
--   has no pgvector (R-D3).
--
-- Additive only.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ---------------------------------------------------------------- courses
-- R-D2: catalogue facts win; the engine KB adds type, offering terms and the solver's prerequisite tree. A full
-- outer join, so an engine course missing from the catalogue (the placeholder KB) is still answerable.
CREATE VIEW kb.v_course_card AS
WITH cat AS (SELECT * FROM kb.catalogue_course WHERE invalid_at IS NULL),
     eng AS (SELECT * FROM kb.course WHERE invalid_at IS NULL)
SELECT coalesce(cat.code, eng.code)                            AS code,
       coalesce(cat.title, eng.title)                          AS title,
       coalesce(cat.dept, eng.dept)                            AS dept,
       coalesce(cat.credits_total, eng.credits::float8)        AS credits,
       cat.credits ->> 'raw'                                   AS ltp,
       cat.content,
       cat.topics,
       cat.prerequisites ->> 'raw'                             AS prereq_text,
       coalesce((cat.prerequisites ->> 'none_stated')::boolean, false) AS prereq_none_stated,
       (SELECT coalesce(jsonb_agg(jsonb_build_object('code', p.prereq_code, 'group', p.hard_group,
                                                     'expression', p.expression) ORDER BY p.ord), '[]'::jsonb)
          FROM kb.catalogue_prereq p
         WHERE p.course_code = coalesce(cat.code, eng.code) AND p.invalid_at IS NULL) AS prereq_edges,
       cat.cross_listed,
       cat.in_current_catalogue,
       cat.catalogue_year,
       cat.source_page,
       (cat.code IS NOT NULL)                                  AS in_catalogue,
       (eng.code IS NOT NULL)                                  AS in_engine_kb,
       eng.title                                               AS engine_title,
       eng.credits                                             AS engine_credits,
       eng.type                                                AS course_type,
       eng.offered_in,
       eng.prereq_expr,
       eng.anti_req,
       coalesce(cat.source_type, eng.source_type)              AS source_type,
       coalesce(cat.source_url, eng.source_url)                AS source_url,
       coalesce(cat.ingest_run_id, eng.ingest_run_id)          AS ingest_run_id,
       coalesce(cat.as_of_semester, eng.as_of_semester)        AS as_of_semester
FROM cat FULL OUTER JOIN eng ON eng.code = cat.code;

-- ---------------------------------------------------------------- skills (five vocabularies, tagged by list)
CREATE VIEW kb.v_skill AS
SELECT id AS skill_id, name, 'engine' AS skill_list, kind, NULL::text AS domain, '[]'::jsonb AS aliases,
       source_type, source_url, ingest_run_id, as_of_semester
  FROM kb.skill WHERE invalid_at IS NULL
UNION ALL
SELECT id, name, 'course', NULL, NULL, aliases, source_type, source_url, ingest_run_id, as_of_semester
  FROM kb.course_skill WHERE invalid_at IS NULL
UNION ALL
SELECT id, name, 'noncourse', NULL, NULL, aliases, source_type, source_url, ingest_run_id, as_of_semester
  FROM kb.noncourse_skill WHERE invalid_at IS NULL
UNION ALL
SELECT id, name, 'rubric', NULL, domain, '[]'::jsonb, source_type, source_url, ingest_run_id, as_of_semester
  FROM kb.rubric_skill WHERE invalid_at IS NULL
UNION ALL
SELECT skill_tag, label, 'placement', skill_kind, domain, '[]'::jsonb, source_type, source_url, ingest_run_id,
       as_of_semester
  FROM kb.placement_skill_vocab WHERE invalid_at IS NULL;

-- Which skills a course teaches: weighted workbook rows and rubric links (status + the catalogue excerpt behind it).
CREATE VIEW kb.v_course_skill AS
SELECT m.course_code, m.skill_id, s.name AS skill_name, m.weight, 'workbook' AS basis, NULL::text AS status,
       NULL::text AS evidence, m.source_type, m.source_url, m.ingest_run_id, m.as_of_semester
  FROM kb.course_skill_mapping m JOIN kb.course_skill s ON s.id = m.skill_id AND s.invalid_at IS NULL
 WHERE m.invalid_at IS NULL
UNION ALL
SELECT l.course_code, l.skill_id, r.name, NULL, 'rubric', l.status, l.evidence_preview, l.source_type, l.source_url,
       l.ingest_run_id, l.as_of_semester
  FROM kb.course_rubric_link l JOIN kb.rubric_skill r ON r.id = l.skill_id AND r.invalid_at IS NULL
 WHERE l.invalid_at IS NULL;

-- ---------------------------------------------------------------- topics, goals, paths
CREATE VIEW kb.v_topic AS
SELECT id AS topic_id, title, 'course' AS owner_kind, course_code AS owner_id, teaches, NULL::text AS scope,
       NULL::text AS skill_label, source_type, source_url, ingest_run_id, as_of_semester
  FROM kb.topic WHERE invalid_at IS NULL
UNION ALL
SELECT id, title, 'goal', goal_id, NULL, scope, skill_label, source_type, source_url, ingest_run_id, as_of_semester
  FROM kb.workbook_topic WHERE invalid_at IS NULL;

CREATE VIEW kb.v_goal AS
SELECT id AS goal_id, name, 'engine' AS goal_list, NULL::text AS family, requirements, tags, NULL::text AS note,
       NULL::text AS merged_into, source_type, source_url, ingest_run_id, as_of_semester
  FROM kb.goal_profile WHERE invalid_at IS NULL
UNION ALL
SELECT id, name, 'workbook', source_key, NULL, NULL, note, merged_into, source_type, source_url, ingest_run_id,
       as_of_semester
  FROM kb.workbook_goal WHERE invalid_at IS NULL;

-- The precomputed prerequisite walk per workbook goal (waves, hard groups, ancestors; D18).
CREATE VIEW kb.v_goal_path AS
SELECT g.goal_id, g.topic_id, t.code, t.title, t.skill_label, g.hard_wave, g.suggested_wave, g.hard_groups,
       g.ancestors, g.source_type, g.source_url, g.ingest_run_id, g.as_of_semester
  FROM kb.workbook_topic_graph g JOIN kb.workbook_topic t ON t.id = g.topic_id AND t.invalid_at IS NULL
 WHERE g.invalid_at IS NULL;

-- ---------------------------------------------------------------- placement, resources, opportunities
CREATE VIEW kb.v_role_track AS
SELECT t.track_id, t.track_name, t.family_id, f.family_name, t.example_roles, t.example_companies,
       t.goal_profile_ids, t.recruiting_cycles, t.as_of,
       (SELECT coalesce(jsonb_agg(jsonb_build_object('tag', s.skill_tag, 'label', v.label, 'emphasis', s.emphasis)
                                  ORDER BY s.ord), '[]'::jsonb)
          FROM kb.placement_track_skill s
          LEFT JOIN kb.placement_skill_vocab v ON v.skill_tag = s.skill_tag AND v.invalid_at IS NULL
         WHERE s.track_id = t.track_id AND s.invalid_at IS NULL) AS skills,
       (SELECT coalesce(jsonb_agg(r.round_type ORDER BY r.ord), '[]'::jsonb)
          FROM kb.placement_track_round r WHERE r.track_id = t.track_id AND r.invalid_at IS NULL) AS rounds,
       (SELECT count(*) FROM kb.placement_track_insight i
         WHERE i.track_id = t.track_id AND i.invalid_at IS NULL) AS insight_count,
       t.source_type, t.source_url, t.ingest_run_id, t.as_of_semester
  FROM kb.placement_role_track t
  LEFT JOIN kb.placement_role_family f ON f.family_id = t.family_id AND f.invalid_at IS NULL
 WHERE t.invalid_at IS NULL;

-- Placement-cell sentences per track, verbatim, with their kind and claim strength (D20): chat quotes, never rewrites
CREATE VIEW kb.v_track_insight AS
SELECT insight_id, track_id, kind, claim_strength, companies, text, source_ids, source_status, source_type,
       source_url, ingest_run_id, as_of_semester
  FROM kb.placement_track_insight WHERE invalid_at IS NULL;

CREATE VIEW kb.v_practice_item AS
SELECT id AS item_id, title, type, difficulty, time_limit_s, topic_ids, skills_evaluated, source_type, source_url,
       ingest_run_id, as_of_semester
  FROM kb.practice_item WHERE invalid_at IS NULL;

CREATE VIEW kb.v_resource AS
SELECT id AS resource_id, title, provider, format, 'kb' AS resource_list, covers, credit_eligible,
       NULL::text AS url, source_type, source_url, ingest_run_id, as_of_semester
  FROM kb.resource WHERE invalid_at IS NULL
UNION ALL
SELECT resource_id, name, NULL, resource_type, 'placement', jsonb_build_array(track_id), NULL, url, source_type,
       source_url, ingest_run_id, as_of_semester
  FROM kb.placement_resource WHERE invalid_at IS NULL
UNION ALL
SELECT id, title, NULL, 'reference', 'workbook', '[]'::jsonb, NULL, url, source_type, source_url, ingest_run_id,
       as_of_semester
  FROM kb.workbook_reference WHERE invalid_at IS NULL;

CREATE VIEW kb.v_opportunity AS
SELECT id AS opportunity_id, title, kind, "date", tags, skills, duration_min, source_type, source_url,
       ingest_run_id, as_of_semester
  FROM kb.opportunity WHERE invalid_at IS NULL;

-- ---------------------------------------------------------------- careers (R-D6: chat reads the D24 map too)
CREATE VIEW kb.v_career AS
SELECT c.career_id, c.name, c.base_role, c.levels, c.aliases, c.description, c.description_source,
       c.extra -> 'alt_descriptions' AS alt_descriptions,
       (SELECT jsonb_object_agg(k.kind, k.n) FROM (SELECT s.kind, count(*) AS n FROM kb.career_signal s
                                                    WHERE s.career_id = c.career_id AND s.invalid_at IS NULL
                                                    GROUP BY s.kind) k) AS signal_counts,
       c.source_type, c.source_url, c.ingest_run_id, c.as_of_semester
  FROM kb.career c WHERE c.invalid_at IS NULL;

CREATE VIEW kb.v_career_signal AS
SELECT signal_id, kind, text, career_id, stated_title, source_type, source_url, ingest_run_id, as_of_semester
  FROM kb.career_signal WHERE invalid_at IS NULL;

-- ---------------------------------------------------------------- the student's own data (engine-owned, R-D1)
CREATE VIEW student.v_profile AS
SELECT student_id, programme_id, current_year, current_term, cpi, terms_remaining, synthetic
  FROM student.student WHERE invalid_at IS NULL;

CREATE VIEW student.v_course_record AS
SELECT student_id, status, code, term, grade, evidence_strength
  FROM student.course_record WHERE invalid_at IS NULL;

CREATE VIEW student.v_mastery AS
SELECT d.student_id, s.key AS skill_id, (s.value ->> 'p_mastery')::float8 AS p_mastery,
       (s.value ->> 'level_estimate')::float8 AS level_estimate, (s.value ->> 'has_practice')::boolean AS has_practice,
       (s.value ->> 'has_theory')::boolean AS has_theory
  FROM student.engine_doc d, jsonb_each(coalesce(d.doc -> 'skills', '{}'::jsonb)) s
 WHERE d.part = 'mastery' AND d.invalid_at IS NULL;

CREATE VIEW student.v_active_goal AS
SELECT d.student_id, g ->> 'goal_id' AS goal_id, g ->> 'profile_ref' AS profile_ref, g ->> 'stream' AS stream,
       g ->> 'target_date' AS target_date
  FROM student.engine_doc d, jsonb_array_elements(coalesce(d.doc -> 'active_goals', '[]'::jsonb)) g
 WHERE d.part = 'goals' AND d.invalid_at IS NULL AND g ->> 'status' = 'ACTIVE' AND g ->> 'invalid_at' IS NULL;

-- ---------------------------------------------------------------- derived search tables (no history)
CREATE TABLE kb.entity_search (
    entity_ref  text PRIMARY KEY,                -- "course:CHE221", "skill:cs_sql", "career:car_...", ...
    entity_type text NOT NULL,
    label       text NOT NULL,
    aliases     text[] NOT NULL DEFAULT '{}',
    search_text text NOT NULL,                   -- label + aliases + code, normalised: what trigram and FTS match
    tsv         tsvector NOT NULL,
    detail      jsonb NOT NULL DEFAULT '{}'::jsonb,  -- small display hints (dept, list, family)
    built_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX entity_search_trgm ON kb.entity_search USING gin (search_text gin_trgm_ops);
CREATE INDEX entity_search_tsv ON kb.entity_search USING gin (tsv);
CREATE INDEX entity_search_type ON kb.entity_search (entity_type);

CREATE TABLE kb.entity_embedding (
    entity_ref  text NOT NULL,
    model       text NOT NULL,                   -- the LiteLLM model id that produced the vector
    text_hash   text NOT NULL,                   -- sha256 of the embedded text; a mismatch means re-embed
    dims        integer NOT NULL CHECK (dims > 0),
    vector      real[] NOT NULL CHECK (cardinality(vector) = dims),
    embedded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (entity_ref, model)
);

-- ---------------------------------------------------------------- the read-only role
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kb_reader') THEN
        CREATE ROLE kb_reader NOLOGIN;
    END IF;
END $$;
-- the connection that serves chat switches to kb_reader with SET ROLE, so its own login must be a member
DO $$ BEGIN EXECUTE format('GRANT kb_reader TO %I', current_user); END $$;
GRANT USAGE ON SCHEMA kb, student TO kb_reader;
GRANT SELECT ON kb.v_course_card, kb.v_skill, kb.v_course_skill, kb.v_topic, kb.v_goal, kb.v_goal_path,
                kb.v_role_track, kb.v_track_insight, kb.v_practice_item, kb.v_resource, kb.v_opportunity,
                kb.v_career, kb.v_career_signal,
                kb.entity_search, kb.entity_embedding,
                student.v_profile, student.v_course_record, student.v_mastery, student.v_active_goal
             TO kb_reader;
-- careers.search() (D24) reads these three tables directly; chat reuses it so onboarding and chat rank alike
GRANT SELECT ON kb.career, kb.career_signal, kb.career_embedding TO kb_reader;
