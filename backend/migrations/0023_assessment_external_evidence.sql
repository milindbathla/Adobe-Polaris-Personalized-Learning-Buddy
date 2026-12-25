-- 0023: evidence from other engines reaching the assessment engine's mastery (decision D52). The assessment engine
-- holds the one mastery value per skill (BKT P(L), D36). Until now only its own quiz attempts moved it; teach-back
-- results (voice_learn/teachback, teachback.mastery_push) now arrive through AssessmentService.record_external_evidence
-- (gateway tool assessment.record_external_evidence).
--
--   assessment.external_evidence  one applied piece of outside evidence: which skill, the score y (0-1), the evidence
--                                 weight w (0-1), the Bloom level it counts at, and P(L) / theta before and after.
--                                 The row is written in the same transaction as the engine state it changed, and
--                                 (source, evidence_id) is unique, so a retried push is never counted twice. It is
--                                 also the audit record of that write (the assessment engine has no audit log).
--
-- Students reference student.student, like assessment.engine_state. Skills are natural keys (the catalogue is
-- derived, D33). Append-only: a row is never updated. Additive only.

CREATE TABLE assessment.external_evidence (
    source          text    NOT NULL CHECK (source ~ '^[a-z_]+$'),         -- 'teachback'
    evidence_id     text    NOT NULL CHECK (btrim(evidence_id) <> ''),      -- the source's idempotency key
    student_id      text    NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    skill_id        text    NOT NULL,
    y               double precision NOT NULL CHECK (y BETWEEN 0 AND 1),
    w               double precision NOT NULL CHECK (w BETWEEN 0 AND 1),
    bloom_level     integer NOT NULL CHECK (bloom_level BETWEEN 1 AND 6),
    p_before        double precision NOT NULL CHECK (p_before BETWEEN 0 AND 1),
    p_after         double precision NOT NULL CHECK (p_after BETWEEN 0 AND 1),
    theta_before    double precision NOT NULL,
    theta_after     double precision NOT NULL,
    observed_at     timestamptz NOT NULL,                                   -- when the student produced it
    applied_at      timestamptz NOT NULL DEFAULT now(),
    detail          jsonb   NOT NULL DEFAULT '{}'::jsonb,                    -- the source's context (session, SOLO level)
    PRIMARY KEY (source, evidence_id)
);
CREATE INDEX external_evidence_student ON assessment.external_evidence (student_id, applied_at);
