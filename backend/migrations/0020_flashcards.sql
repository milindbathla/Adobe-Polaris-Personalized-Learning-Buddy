-- 0019: the Flashcard Engine's decks and cards (README, "Database Schema").
--
-- Needs 0001_kb_and_student.sql first: it creates schema `student`, `student.student` and
-- `admin.enable_history`. Numbered to follow the platform's migrations, so it can be copied there as is.
-- Uploaded files are not stored in Postgres: `sources` holds their relative paths and hashes.

CREATE TABLE student.flashcard_deck (
    deck_id       TEXT        PRIMARY KEY,
    student_id    TEXT        NOT NULL REFERENCES student.student(student_id) ON UPDATE CASCADE,
    title         TEXT        NOT NULL DEFAULT '',
    course_code   TEXT        NOT NULL DEFAULT '',   -- natural key into kb.catalogue_course / kb.course
    topic_id      TEXT        NOT NULL DEFAULT '',   -- natural key into kb.topic / kb.workbook_topic
    skill_id      TEXT        NOT NULL DEFAULT '',   -- natural key into kb.skill / kb.noncourse_skill / kb.course_skill
    model         TEXT        NOT NULL,
    sources       JSONB       NOT NULL DEFAULT '[]'::jsonb,  -- [{file_name, local_path, file_sha256, byte_size}]
    warnings      JSONB       NOT NULL DEFAULT '[]'::jsonb,  -- ["..."]
    generated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    origin        TEXT        NOT NULL DEFAULT 'engine',
    extra         JSONB       NOT NULL DEFAULT '{}'::jsonb,
    version       INTEGER     NOT NULL DEFAULT 1,
    valid_from    TIMESTAMPTZ NOT NULL DEFAULT now(),
    invalid_at    TIMESTAMPTZ
);

CREATE TABLE student.flashcard (
    deck_id         TEXT        NOT NULL REFERENCES student.flashcard_deck(deck_id) ON UPDATE CASCADE,
    card_id         TEXT        NOT NULL,
    student_id      TEXT        NOT NULL REFERENCES student.student(student_id) ON UPDATE CASCADE,
    position        INTEGER     NOT NULL,
    question        TEXT        NOT NULL,
    answer          TEXT        NOT NULL,
    answer_is_list  BOOLEAN     NOT NULL DEFAULT FALSE,
    type            TEXT        NOT NULL DEFAULT 'basic'
                    CHECK (type IN ('basic', 'definition', 'cloze', 'list')),
    difficulty      TEXT        NOT NULL DEFAULT 'medium'
                    CHECK (difficulty IN ('easy', 'medium', 'hard')),
    topic           TEXT        NOT NULL DEFAULT '',
    topic_id        TEXT        NOT NULL DEFAULT '',
    skill_id        TEXT        NOT NULL DEFAULT '',
    tags            JSONB       NOT NULL DEFAULT '[]'::jsonb,
    source_file     TEXT        NOT NULL DEFAULT '',
    location        TEXT        NOT NULL DEFAULT '',
    origin          TEXT        NOT NULL DEFAULT 'engine',
    extra           JSONB       NOT NULL DEFAULT '{}'::jsonb,
    version         INTEGER     NOT NULL DEFAULT 1,
    valid_from      TIMESTAMPTZ NOT NULL DEFAULT now(),
    invalid_at      TIMESTAMPTZ,
    PRIMARY KEY (deck_id, card_id),
    UNIQUE (deck_id, position)
);

CREATE INDEX flashcard_deck_student ON student.flashcard_deck (student_id, generated_at DESC);
CREATE INDEX flashcard_student_topic ON student.flashcard (student_id, topic);
CREATE INDEX flashcard_deck_topic ON student.flashcard (deck_id, topic);
CREATE INDEX flashcard_tags_gin ON student.flashcard USING gin (tags);

SELECT admin.enable_history('student', t) FROM unnest(ARRAY['flashcard_deck', 'flashcard']) AS t;
