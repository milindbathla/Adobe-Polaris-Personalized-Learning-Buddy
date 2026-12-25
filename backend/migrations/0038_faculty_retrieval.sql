-- 0038: read-only faculty research-area view and kb_reader grants (additive).
--
--   kb.v_faculty  non-PII projection of kb.faculty (anonymized id/name, unit_code, also_listed, title, appointment,
--                 contact_guidance, research_evidence, research_topics, research_text). Excludes email, profile_url,
--                 other_names, research_source_url and roster_url just as 0035 excludes instructor/PII fields.
--
-- Also grants SELECT to kb_reader on kb.v_faculty, kb.faculty_interest, kb.faculty_embedding and kb.academic_unit
-- so orchestrator/retrieval's read-only session can query faculty research areas safely.

CREATE OR REPLACE VIEW kb.v_faculty AS
SELECT faculty_id,
       name,
       unit_code,
       also_listed,
       title,
       appointment,
       contact_guidance,
       research_evidence,
       research_topics,
       research_text,
       source_type,
       source_url,
       ingest_run_id,
       as_of_semester
FROM kb.faculty
WHERE invalid_at IS NULL;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kb_reader') THEN
        GRANT SELECT ON kb.v_faculty TO kb_reader;
        GRANT SELECT ON kb.faculty_interest TO kb_reader;
        GRANT SELECT ON kb.faculty_embedding TO kb_reader;
        GRANT SELECT ON kb.academic_unit TO kb_reader;
    END IF;
END $$;
