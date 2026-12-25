-- 0029 (D79): practice sets and the monthly capstone project.
--  * student.practice_attempt: one answer in a practice set. Practice sets are sampled from kb.source_question by
--    course and never count towards mastery; they feed behaviour tracking and an ordering signal only.
--  * student.assignment gains kind 'project' (the monthly capstone) and status 'completed'.
--  * student.study_session gains kind 'practice' (time spent in a practice set).
--  * student.engine_doc gains part 'practice_signals' (the recommender's per-course practice outcomes).
-- The three CHECK changes only widen the allowed values (no row can become invalid); recorded in docs/DECISIONS.md.

CREATE TABLE student.practice_attempt (
    attempt_id   text PRIMARY KEY CHECK (attempt_id ~ '^[A-Za-z0-9_.:-]{1,80}$'),
    student_id   text NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    set_id       text NOT NULL CHECK (set_id ~ '^[A-Za-z0-9_.:-]{1,80}$'),
    course_code  text NOT NULL,
    question_id  text NOT NULL,                       -- kb.source_question.question_id
    seq          integer NOT NULL CHECK (seq BETWEEN 1 AND 100),
    answer       text NOT NULL DEFAULT '' CHECK (length(answer) <= 20000),
    grading      text NOT NULL CHECK (grading IN ('auto', 'self')),
    result       text CHECK (result IS NULL OR result IN ('correct', 'partial', 'wrong', 'skipped')),
    score        double precision CHECK (score IS NULL OR score BETWEEN 0 AND 1),
    seconds      integer CHECK (seconds IS NULL OR seconds BETWEEN 0 AND 86400),
    block_event_id text,                               -- the calendar block the set was opened from, if any
    answered_at  timestamptz,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at   timestamptz NOT NULL DEFAULT now(),
    origin text NOT NULL DEFAULT 'student', source_type text NOT NULL DEFAULT 'synthetic',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    UNIQUE (set_id, seq)
);
CREATE INDEX practice_attempt_student ON student.practice_attempt (student_id, course_code, created_at DESC)
    WHERE invalid_at IS NULL;
CREATE INDEX practice_attempt_question ON student.practice_attempt (student_id, question_id) WHERE invalid_at IS NULL;
SELECT admin.enable_history('student', 'practice_attempt');

-- sampling by course is the hot path of a practice set
CREATE INDEX IF NOT EXISTS source_question_course ON kb.source_question (course_ref) WHERE invalid_at IS NULL;

ALTER TABLE student.assignment DROP CONSTRAINT assignment_kind_check;
ALTER TABLE student.assignment ADD CONSTRAINT assignment_kind_check CHECK (kind IN ('assignment', 'quiz', 'project'));
ALTER TABLE student.assignment DROP CONSTRAINT assignment_status_check;
ALTER TABLE student.assignment ADD CONSTRAINT assignment_status_check
    CHECK (status IN ('todo', 'in_progress', 'submitted', 'graded', 'cancelled', 'completed'));
ALTER TABLE student.study_session DROP CONSTRAINT study_session_kind_check;
ALTER TABLE student.study_session ADD CONSTRAINT study_session_kind_check
    CHECK (kind IN ('timer', 'manual', 'calendar', 'practice'));
ALTER TABLE student.engine_doc DROP CONSTRAINT engine_doc_part_check;
ALTER TABLE student.engine_doc ADD CONSTRAINT engine_doc_part_check
    CHECK (part IN ('goals', 'mastery', 'preferences', 'plans', 'calendar', 'practice_signals'));
