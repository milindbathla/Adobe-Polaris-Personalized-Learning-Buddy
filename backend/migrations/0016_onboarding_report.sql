-- 0016: the assess.v1 report handed to Personalize (onboarding/DESIGN.md section 6, decision D35). Additive only.
--
-- One row per (assessment_id, assessment_version), written when the student commits onboarding. handed_off_at and
-- handoff record what the orchestrator's Personalize step did with it; a row with handed_off_at NULL is pending and
-- is picked up by the orchestrator's sweep, so a failed in-process handoff is retried, never lost.

CREATE TABLE onboarding.report (
    assessment_id      text NOT NULL,
    assessment_version integer NOT NULL CHECK (assessment_version > 0),
    student_id         text NOT NULL,
    session_id         text NOT NULL REFERENCES onboarding.session ON UPDATE CASCADE,
    report             jsonb NOT NULL,           -- the assess.v1 document
    created_at         timestamptz NOT NULL,
    handed_off_at      timestamptz,
    handoff            jsonb NOT NULL DEFAULT '{}'::jsonb,  -- what Personalize did: entries, follow-ups, plan
    attempts           integer NOT NULL DEFAULT 0,
    last_error         text,
    PRIMARY KEY (assessment_id, assessment_version)
);
CREATE INDEX onboarding_report_student ON onboarding.report (student_id, created_at DESC);
CREATE INDEX onboarding_report_pending ON onboarding.report (created_at) WHERE handed_off_at IS NULL;
