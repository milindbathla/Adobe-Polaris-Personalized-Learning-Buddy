-- Emo-Learn Behavioural Analysis Tables (Section 10)
-- Extends existing Personalization Agent PostgreSQL storage without creating a parallel database.

CREATE TABLE IF NOT EXISTS student_behaviour_signals (
    signal_id           TEXT PRIMARY KEY,
    student_id          TEXT NOT NULL,
    classifier_id       TEXT NOT NULL,
    category            TEXT NOT NULL,
    source_component    TEXT NOT NULL,
    session_id          TEXT NOT NULL,
    message_id          TEXT NOT NULL,
    evidence            JSONB NOT NULL DEFAULT '[]'::jsonb,
    confidence          DOUBLE PRECISION NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    classification_status TEXT NOT NULL CHECK (classification_status IN ('candidate', 'validated', 'rejected')),
    rejection_reason    TEXT,
    source_type         TEXT NOT NULL CHECK (source_type IN ('explicit', 'inferred', 'observed')),
    preference_value    TEXT,
    topic_context       TEXT,
    observed_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    definition_version  TEXT NOT NULL DEFAULT '1.0.0',
    is_transient        BOOLEAN NOT NULL DEFAULT FALSE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_sbs_student_classifier
    ON student_behaviour_signals (student_id, classifier_id, observed_at DESC);

CREATE INDEX IF NOT EXISTS idx_sbs_student_status
    ON student_behaviour_signals (student_id, classification_status);

CREATE TABLE IF NOT EXISTS student_behaviour_profile (
    student_id          TEXT NOT NULL,
    profile_dimension   TEXT NOT NULL CHECK (profile_dimension IN (
                            'learning_preferences',
                            'problem_solving',
                            'emotional_state',
                            'learning_execution',
                            'interaction_preferences'
                        )),
    classifier_id       TEXT NOT NULL,
    topic_context       TEXT NOT NULL DEFAULT '',
    profile_value       JSONB NOT NULL DEFAULT 'true'::jsonb,
    confidence          DOUBLE PRECISION NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    evidence_count      INTEGER NOT NULL DEFAULT 0,
    last_observed_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    source_type         TEXT NOT NULL CHECK (source_type IN ('explicit', 'inferred', 'observed')),
    evidence_refs       JSONB NOT NULL DEFAULT '[]'::jsonb,
    contradiction_count INTEGER NOT NULL DEFAULT 0,
    student_corrected   BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (student_id, profile_dimension, classifier_id, topic_context)
);

CREATE INDEX IF NOT EXISTS idx_sbp_student
    ON student_behaviour_profile (student_id);
