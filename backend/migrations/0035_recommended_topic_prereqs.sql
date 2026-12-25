-- Weighted topic prerequisites (D112). The goal workbooks score each topic edge 5 (required) or 4 (recommended);
-- the engine kept only 5. kb.topic gains recommended_topics: the strength-4 prerequisites, of which the planner has
-- the student do a share (scheduler.recommended_prereq_share) before the topic. Additive.
ALTER TABLE kb.topic ADD COLUMN IF NOT EXISTS recommended_topics jsonb NOT NULL DEFAULT '[]'::jsonb;
SELECT admin.enable_history('kb', 'topic');  -- adds the new column to kb.topic_history
