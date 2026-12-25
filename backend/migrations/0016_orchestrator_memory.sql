-- 0016: the orchestrator's per-student memory in Postgres (CLAUDE.md step S0.5; docs/DATA_SCOPE.md change 2;
-- decisions D34, D37). Written by orchestrator/memory/pg_files.py behind the same interface as the JSON files.
--
-- One row per record, keyed by student_id with a foreign key to the shared record (student.student, D34):
--   persona_entry   one persona-memory entry (PersonaEntry); the full record is ``doc``
--   semantic_fact   one semantic fact (SemanticFact)
--   episode         one closed conversation episode (EpisodeRecord)
--   turn            one chat turn (student or buddy)
--   state           the orchestrator's own state per student (pins, cards, questions, sessions, ...)
--   audit           one audit record (AuditRecord), append-only
-- The records carry their own bi-temporal fields (valid_from, invalid_at, version, supersedes) inside ``doc``.
-- No <table>_history copies: "forget" must erase a memory's words, and a history copy would keep them (D37).
-- The change-event log is not persisted (D37). Additive only.

CREATE SCHEMA IF NOT EXISTS orchestrator;

CREATE TABLE orchestrator.persona_entry (
    student_id  text NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    entry_id    text PRIMARY KEY,
    ord         integer NOT NULL,                  -- position in the student's list (insertion order)
    kind        text NOT NULL,
    status      text NOT NULL,
    text        text NOT NULL DEFAULT '',
    doc         jsonb NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE orchestrator.semantic_fact (
    student_id  text NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    fact_id     text PRIMARY KEY,
    ord         integer NOT NULL,
    kind        text NOT NULL,
    status      text NOT NULL,
    text        text NOT NULL DEFAULT '',
    doc         jsonb NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE orchestrator.episode (
    student_id  text NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    episode_id  text PRIMARY KEY,
    ord         integer NOT NULL,
    session_id  text NOT NULL DEFAULT '',
    doc         jsonb NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE orchestrator.turn (
    student_id  text NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    turn_id     text NOT NULL,
    ord         integer NOT NULL,
    role        text NOT NULL DEFAULT '',
    session_id  text NOT NULL DEFAULT '',
    at          text,                              -- the kernel's clock, ISO text as written
    text        text NOT NULL DEFAULT '',
    doc         jsonb NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (student_id, turn_id)
);

CREATE TABLE orchestrator.state (
    student_id  text PRIMARY KEY REFERENCES student.student ON UPDATE CASCADE,
    doc         jsonb NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE orchestrator.audit (
    seq         bigserial PRIMARY KEY,
    audit_id    text NOT NULL UNIQUE,
    student_id  text NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    at          text NOT NULL,
    actor       text NOT NULL,
    command     text,
    outcome     text NOT NULL,
    doc         jsonb NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX persona_entry_student ON orchestrator.persona_entry (student_id, ord);
CREATE INDEX semantic_fact_student ON orchestrator.semantic_fact (student_id, ord);
CREATE INDEX episode_student ON orchestrator.episode (student_id, ord);
CREATE INDEX turn_student ON orchestrator.turn (student_id, ord);
CREATE INDEX audit_student ON orchestrator.audit (student_id, seq);
