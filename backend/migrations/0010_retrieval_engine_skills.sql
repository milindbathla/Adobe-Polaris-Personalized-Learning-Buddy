-- 0010: the engine KB's own course -> skill links join kb.v_course_skill ("Learning Buddy Retrieval Build Plan.md",
-- decision D28). 0007 was applied to the compose database before this branch was written, so it lands here instead of
-- in 0007 (migrations are never edited once applied). Without it, "explain heat transfer" could not find CHE212: the
-- engine skill sk_heat_transfer has no workbook or rubric course link, only the engine topics' "teaches" lists.
--
-- Same columns, one more UNION branch: CREATE OR REPLACE keeps the view's grants (kb_reader). Additive only.
CREATE OR REPLACE VIEW kb.v_course_skill AS
SELECT m.course_code, m.skill_id, s.name AS skill_name, m.weight, 'workbook' AS basis, NULL::text AS status,
       NULL::text AS evidence, m.source_type, m.source_url, m.ingest_run_id, m.as_of_semester
  FROM kb.course_skill_mapping m JOIN kb.course_skill s ON s.id = m.skill_id AND s.invalid_at IS NULL
 WHERE m.invalid_at IS NULL
UNION ALL
SELECT l.course_code, l.skill_id, r.name, NULL, 'rubric', l.status, l.evidence_preview, l.source_type, l.source_url,
       l.ingest_run_id, l.as_of_semester
  FROM kb.course_rubric_link l JOIN kb.rubric_skill r ON r.id = l.skill_id AND r.invalid_at IS NULL
 WHERE l.invalid_at IS NULL
UNION ALL
-- the engine KB's own course -> skill links, through its topics (what the planner uses)
SELECT t.course_code, x ->> 'skill_id', s.name, max((x ->> 'weight')::float8), 'engine', NULL, NULL,
       max(t.source_type), max(t.source_url), max(t.ingest_run_id), max(t.as_of_semester)
  FROM kb.topic t, jsonb_array_elements(coalesce(t.teaches, '[]'::jsonb)) x
  JOIN kb.skill s ON s.id = x ->> 'skill_id' AND s.invalid_at IS NULL
 WHERE t.invalid_at IS NULL AND t.course_code IS NOT NULL
 GROUP BY t.course_code, x ->> 'skill_id', s.name;
