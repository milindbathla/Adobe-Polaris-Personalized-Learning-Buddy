-- Topic prep hours (D129): hours to revise a topic or prepare for an exam or a short-term goal, against study_hours
-- (learning it from scratch). Data like study_hours; nullable here only because migrations are additive.
ALTER TABLE kb.topic ADD COLUMN IF NOT EXISTS prep_hours double precision CHECK (prep_hours >= 0);
SELECT admin.enable_history('kb', 'topic');  -- adds the new column to kb.topic_history
