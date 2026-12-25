-- 0035: skill-to-hours for the V2 agent (docs/ARCHITECTURE_V2.md). Additive: one plain view and one grant.
--
--   kb.v_lecture_skill_hours  one row per (skill, lecture) from kb.nptel_lecture_skill, with the lecture's length and
--                             its course's published video hours. Duplicate mapping rows for one lecture and skill
--                             cannot exist (primary key), and a lecture that is no longer valid is left out. chat's
--                             skill_hours tool sums duration_s * coverage_weight / 3600 per skill from it; a lecture
--                             with no length (duration_s 0 or null) falls back to video_hours / total_lectures of its
--                             course and is flagged as estimated.
--
-- The chat role (kb_reader) cannot read kb.nptel_lecture or kb.nptel_course directly; this view exposes only the
-- columns the computation needs, never the rows' summaries or instructor fields.

CREATE OR REPLACE VIEW kb.v_lecture_skill_hours AS
SELECT ls.skill_id,
       ls.course_id,
       ls.lecture_number,
       ls.coverage_weight,
       ls.mapping_source,
       ls.nptel_skill_label,
       l.title           AS lecture_title,
       l.duration_s,
       c.title           AS course_title,
       c.video_hours,
       c.total_lectures,
       l.source_type,
       l.source_url,
       l.ingest_run_id,
       ls.built_at
FROM kb.nptel_lecture_skill ls
JOIN kb.nptel_lecture l ON l.course_id = ls.course_id AND l.lecture_number = ls.lecture_number
                       AND l.invalid_at IS NULL
LEFT JOIN kb.nptel_course c ON c.course_id = ls.course_id AND c.invalid_at IS NULL;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kb_reader') THEN
        GRANT SELECT ON kb.v_lecture_skill_hours TO kb_reader;
        GRANT SELECT ON kb.nptel_lecture_rubric TO kb_reader;
    END IF;
END $$;
