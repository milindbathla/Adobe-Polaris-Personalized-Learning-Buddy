-- 0028: the student's own short-term goals ("finish Optics by Friday"): near-term, ticked off, separate from the
-- career goals the planner plans towards (student.engine_doc goals). Exams and tests on the calendar are shown next
-- to them as short-term goals too, but are read from the calendar, not stored here. Additive only.

CREATE TABLE student.short_goal (
    goal_id     text PRIMARY KEY CHECK (goal_id ~ '^[A-Za-z0-9_.:-]{1,80}$'),
    student_id  text NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    title       text NOT NULL CHECK (length(title) BETWEEN 1 AND 160),
    due_at      timestamptz,
    course_code text,
    status      text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done', 'dropped')),
    done_at     timestamptz,
    created_by  text NOT NULL DEFAULT 'student' CHECK (created_by IN ('student', 'agent', 'admin')),
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    origin text NOT NULL DEFAULT 'student', source_type text NOT NULL DEFAULT 'synthetic',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);
CREATE INDEX short_goal_student ON student.short_goal (student_id, status, due_at) WHERE invalid_at IS NULL;
SELECT admin.enable_history('student', 'short_goal');
