-- 0027: PDFs a student uploads to the workbook (notes and flashcards). The file is kept in Postgres (one store,
-- CLAUDE.md section 3; `make reset` erases it with everything else). Its text becomes a note (student.note): pages with
-- a text layer are read locally, scanned pages by an OCR model through OpenRouter (LiteLLM). Additive only.

CREATE TABLE student.document (
    document_id  text PRIMARY KEY CHECK (document_id ~ '^[A-Za-z0-9_.:-]{1,80}$'),
    student_id   text NOT NULL REFERENCES student.student ON UPDATE CASCADE,
    filename     text NOT NULL CHECK (length(filename) BETWEEN 1 AND 200),
    content_type text NOT NULL DEFAULT 'application/pdf',
    byte_size    integer NOT NULL CHECK (byte_size BETWEEN 1 AND 20971520),
    sha256       text NOT NULL,
    content      bytea NOT NULL,
    pages        integer NOT NULL DEFAULT 0,
    text_pages   integer NOT NULL DEFAULT 0,          -- read from the PDF's own text layer
    ocr_pages    integer NOT NULL DEFAULT 0,          -- read by the OCR model
    ocr_model    text NOT NULL DEFAULT '',
    status       text NOT NULL DEFAULT 'stored' CHECK (status IN ('stored', 'read', 'partly_read', 'unreadable')),
    message      text NOT NULL DEFAULT '',
    note_id      text REFERENCES student.note ON UPDATE CASCADE,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at   timestamptz NOT NULL DEFAULT now(),
    origin text NOT NULL DEFAULT 'student', source_type text NOT NULL DEFAULT 'synthetic',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);
CREATE INDEX document_student ON student.document (student_id, created_at DESC) WHERE invalid_at IS NULL;
-- the same file uploaded twice is one document (idempotent upload)
CREATE UNIQUE INDEX document_student_sha ON student.document (student_id, sha256) WHERE invalid_at IS NULL;
