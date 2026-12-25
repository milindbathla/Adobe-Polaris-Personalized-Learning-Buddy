-- Stored hours for goal-workbook topics, like kb.topic: study_hours (learn it from scratch) and prep_hours (revise it
-- or prepare for a short-term goal). The workbook gives no time of its own and most topics list no resource, so
-- they came out at 0 hours and only check quizzes were scheduled. 1 h per topic, prep 0.4 of that; data, editable.
ALTER TABLE kb.workbook_topic ADD COLUMN IF NOT EXISTS study_hours double precision CHECK (study_hours >= 0);
ALTER TABLE kb.workbook_topic ADD COLUMN IF NOT EXISTS prep_hours double precision CHECK (prep_hours >= 0);
UPDATE kb.workbook_topic SET study_hours = 1.0, prep_hours = 0.4 WHERE study_hours IS NULL;
SELECT admin.enable_history('kb', 'workbook_topic');
