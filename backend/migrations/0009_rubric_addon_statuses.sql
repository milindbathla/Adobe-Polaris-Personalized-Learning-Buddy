-- 0009: widen the rubric status vocabularies for the add-on records of the course -> skill rubric workbook (D27).
--
-- The add-on screens courses the original catalogue lacked from a course-levels source: some from the course's own
-- syllabus, some provisionally from a variant or proposal, some only by comparison with a similar course elsewhere,
-- a few from activity rules. Each keeps its own status so later weights can tell them apart.
--
-- Only CHECK constraints are replaced, each with a strict superset of its old values: no table, column or row
-- changes, so this stays within the additive rule (CLAUDE.md 9.1). History tables carry no CHECK constraints.

ALTER TABLE kb.course_rubric_record DROP CONSTRAINT course_rubric_record_mapping_status_check,
    ADD CONSTRAINT course_rubric_record_mapping_status_check CHECK (mapping_status IN
        ('scored', 'title_leads_only', 'no_match', 'insufficient_description',
         'provisional_scored', 'comparison_only', 'activity_rules_only'));

ALTER TABLE kb.course_rubric_record DROP CONSTRAINT course_rubric_record_description_status_check,
    ADD CONSTRAINT course_rubric_record_description_status_check CHECK (description_status IN
        ('available', 'limited', 'partial', 'missing',
         'own_course', 'own_variant_or_proposal', 'own_comparison', 'peer_institute_comparison',
         'international_comparison', 'activity_rules'));

ALTER TABLE kb.course_rubric_link DROP CONSTRAINT course_rubric_link_status_check,
    ADD CONSTRAINT course_rubric_link_status_check CHECK (status IN
        ('explicit', 'conditional', 'title_lead', 'provisional', 'provisional_optional', 'comparison_title_lead'));

ALTER TABLE kb.course_rubric_link DROP CONSTRAINT course_rubric_link_check,
    ADD CONSTRAINT course_rubric_link_check CHECK
        (status NOT IN ('title_lead', 'comparison_title_lead') OR explicit_components = '[]'::jsonb);

ALTER TABLE kb.course_rubric_evidence DROP CONSTRAINT course_rubric_evidence_classification_check,
    ADD CONSTRAINT course_rubric_evidence_classification_check CHECK (classification IN
        ('explicit', 'conditional', 'provisional', 'optional_route'));
