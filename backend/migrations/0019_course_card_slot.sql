-- 0019: kb.v_course_card gains the engine course's department and extra fields (D48), so the chat's course card
-- can say which slot a course fills for the asking student's programme (CS330 is DC for B.Tech CSE, an open
-- elective for B.Tech ChE). The view is the 0007 view with two columns appended; no column is dropped or renamed.
-- Additive only.

CREATE OR REPLACE VIEW kb.v_course_card AS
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
       coalesce(cat.as_of_semester, eng.as_of_semester)        AS as_of_semester,
       eng.dept                                                AS engine_dept,
       coalesce(eng.extra, '{}'::jsonb)                        AS engine_extra
FROM cat FULL OUTER JOIN eng ON eng.code = cat.code;
