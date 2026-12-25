-- Skill object and topic study hours (D112).
--  * kb.topic gains study_hours: the hours a student with no mastery needs for the topic. The recommender reads
--    it as data (no estimate in code); nullable here only because migrations are additive.
--  * student.engine_doc gains part 'skill_set': the courses a student confirmed for a term, whose skills join
--    the student's skill set dated to that term.
ALTER TABLE kb.topic ADD COLUMN IF NOT EXISTS study_hours double precision CHECK (study_hours >= 0);
SELECT admin.enable_history('kb', 'topic');  -- adds the new column to kb.topic_history
ALTER TABLE student.engine_doc DROP CONSTRAINT engine_doc_part_check;
ALTER TABLE student.engine_doc ADD CONSTRAINT engine_doc_part_check
    CHECK (part IN ('goals', 'mastery', 'preferences', 'plans', 'calendar', 'practice_signals', 'skill_set'));
