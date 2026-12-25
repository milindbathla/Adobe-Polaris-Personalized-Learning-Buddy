-- 0018: the active Minors and their course requirements (decision D42). Loaded by backend/app/ingest/minors.py
-- from the compiled Minors workbook listed in data/seed/minors/sources.json.
--
--   minor          one row per active Minor. Discontinued or batch-restricted Minors are not loaded (D42).
--   minor_group    the requirement blocks of a Minor, in printed order:
--                    compulsory      every slot must be taken
--                    choose_n        n_required slots from the list ("Any THREE from")
--                    choose_credits  credits_required credits from the list ("27 credits worth of electives")
--                    cap             at most n_max slots from the list ("at most one MBA course")
--   minor_course   one course option. Rows sharing (minor_id, group_no, slot_no) are alternatives for one slot
--                  ("CS210A / ESO207A"). course_code is the catalogue's code (an old "A" suffix dropped when only
--                  the code without it is catalogued); code_as_printed keeps the source spelling. A placeholder
--                  slot ("DE PG-1", "MEXXXA") has course_code '' and its text in note.
--
-- course_code is a natural key into kb.catalogue_course, not a foreign key: a course that is not ingested yet is a
-- pending_reference warning, never a reject (CLAUDE.md 9.1). Admin-editable (D42); keeps history. Additive only.

CREATE TABLE kb.minor (
    minor_id          text PRIMARY KEY CHECK (minor_id ~ '^[a-z0-9_]+$'),
    title             text NOT NULL CHECK (btrim(title) <> ''),
    dept_codes        jsonb NOT NULL DEFAULT '[]'::jsonb,     -- ["CSE"]; a joint Minor lists every department
    applicability     text NOT NULL DEFAULT '',               -- as printed, e.g. "New UGARC (Y22 and later)"
    batch_from        integer CHECK (batch_from BETWEEN 2000 AND 2100),   -- admission year, inclusive
    batch_to          integer CHECK (batch_to BETWEEN 2000 AND 2100),
    prerequisite_text text NOT NULL DEFAULT '',
    credits_min       integer CHECK (credits_min > 0),
    credits_max       integer CHECK (credits_max > 0),
    remarks           text NOT NULL DEFAULT '',
    parse_status      text NOT NULL CHECK (parse_status IN ('ok', 'needs_review')),
    template_no       text NOT NULL DEFAULT '',
    source_page       integer CHECK (source_page > 0),
    source_revision   text NOT NULL DEFAULT '',
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    CHECK (credits_max IS NULL OR credits_min IS NULL OR credits_max >= credits_min),
    CHECK (batch_to IS NULL OR batch_from IS NULL OR batch_to >= batch_from)
);

CREATE TABLE kb.minor_group (
    minor_id          text NOT NULL REFERENCES kb.minor ON UPDATE CASCADE,
    group_no          integer NOT NULL CHECK (group_no > 0),
    kind              text NOT NULL CHECK (kind IN ('compulsory', 'choose_n', 'choose_credits', 'cap')),
    n_required        integer CHECK (n_required > 0),
    credits_required  integer CHECK (credits_required > 0),
    n_max             integer CHECK (n_max > 0),
    label_as_printed  text NOT NULL DEFAULT '',
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (minor_id, group_no),
    CHECK (kind <> 'choose_n' OR n_required IS NOT NULL),
    CHECK (kind <> 'choose_credits' OR credits_required IS NOT NULL),
    CHECK (kind <> 'cap' OR n_max IS NOT NULL)
);

CREATE TABLE kb.minor_course (
    minor_id          text NOT NULL REFERENCES kb.minor ON UPDATE CASCADE,
    group_no          integer NOT NULL CHECK (group_no > 0),
    slot_no           integer NOT NULL CHECK (slot_no > 0),
    option_no         integer NOT NULL CHECK (option_no > 0),
    course_code       text NOT NULL DEFAULT '',
    code_as_printed   text NOT NULL DEFAULT '',
    credits_as_listed integer CHECK (credits_as_listed > 0),
    note              text NOT NULL DEFAULT '',
    reference_status  text NOT NULL CHECK (reference_status IN ('resolved', 'pending_reference', 'placeholder')),
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'institute', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz,
    PRIMARY KEY (minor_id, group_no, slot_no, option_no),
    CHECK ((reference_status = 'placeholder') = (course_code = ''))
);

CREATE INDEX minor_course_code ON kb.minor_course (course_code);

SELECT admin.enable_history('kb', t) FROM unnest(ARRAY['minor', 'minor_group', 'minor_course']) AS t;

GRANT SELECT ON kb.minor, kb.minor_group, kb.minor_course TO kb_reader;
