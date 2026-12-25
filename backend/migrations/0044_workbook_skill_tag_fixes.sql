-- Goal-workbook topics that the title rules (data/seed/goal_workbooks/mapping_rules.json) linked to a CS skill by a
-- word that means something else in their track. Each pulled its whole track into a student's goal plan: S5099's
-- DSA goal got a drone track's frames and rigid-body topics ("Autopilot stack") and a UX track's design topics
-- ("card sorting"). The same corrections are in mapping_overrides.json, so a re-ingest produces these rows too.
--
-- An UPDATE, not a new row: the keep_history trigger copies the old row into kb.topic_skill_mapping_history and
-- bumps version (bi-temporal history, admin.keep_history). Only rows that still carry a link are touched, so this is
-- a no-op where the fix is already in. To undo: copy course_links back from the history row (or the CSV backup
-- written before this ran on the shared database).
UPDATE kb.topic_skill_mapping
SET course_links = '[]'::jsonb
WHERE invalid_at IS NULL
  AND course_links <> '[]'::jsonb
  AND topic_id IN (
      't1:G25-T025',          -- "Autopilot stack, parameters and companion integration": stack -> sk_dsa
      't1:G13-T007',          -- "Sitemaps, card sorting and tree testing": sorting -> sk_dsa
      'competitive:10-T03',   -- speedcubing "Algorithms, execution, inspection and look-ahead" -> sk_algorithms
      'creative:G03-T006'     -- theatre "Event scripting and audience interaction" -> sk_programming
  );
