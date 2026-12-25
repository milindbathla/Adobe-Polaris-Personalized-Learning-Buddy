-- 0032: product metrics events the web app records (the Metrics page in the DB viewer reads them): the Ask Buddy entry
-- point shown and opened, the 1-5 usefulness rating, the 0-10 NPS answer, each skill's mastery before and after a quiz,
-- and the result of the two-step explain-and-correct check. A plain append-only log in its own table. Additive only.

CREATE TABLE student.metric_event (
    event_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    student_id  text NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('exposure', 'app_open', 'rating', 'nps', 'mastery', 'explain_correct')),
    at          timestamptz NOT NULL DEFAULT now(),
    -- exposure / app_open: the browser session. rating, mastery: the quiz it is about.
    ref         text CHECK (ref IS NULL OR ref ~ '^[A-Za-z0-9_.:-]{1,80}$'),
    -- rating 1-5, nps 0-10
    value       integer,
    -- mastery: one skill with its estimate (0-100) before and after
    skill       text,
    before_score numeric(5, 1) CHECK (before_score BETWEEN 0 AND 100),
    after_score  numeric(5, 1) CHECK (after_score BETWEEN 0 AND 100),
    -- explain_correct: whether each step of the test was passed
    understood  boolean,
    corrected   boolean,
    CHECK ((kind = 'rating' AND value BETWEEN 1 AND 5) OR (kind = 'nps' AND value BETWEEN 0 AND 10) OR (kind NOT IN ('rating', 'nps') AND value IS NULL)),
    CHECK ((kind = 'mastery') = (skill IS NOT NULL AND before_score IS NOT NULL AND after_score IS NOT NULL)),
    CHECK ((kind = 'explain_correct') = (understood IS NOT NULL AND corrected IS NOT NULL))
);
CREATE INDEX metric_event_student ON student.metric_event (student_id, kind, at);
