-- 0024: goal mapping (xls/goal mapping/Goal Mapping.xlsx): what a student does on campus -> the goal it builds
-- toward. Used to suggest which PoR or club a student should take for their goal. Loaded by
-- backend/app/ingest/goal_mapping.py; decisions in docs/DECISIONS.md D53.
--
--   goal_l2               a goal (the source's "Goals DB L2"); linked by exact name to kb.workbook_goal when one exists
--   goal_l3               a role inside a goal ("Goals DB L3"); exactly one parent goal
--   campus_role           something a student can take or join: a PoR (from the PoR sheet) or a club group (from the
--                         club sheet). The list is reviewed seed data (data/seed/goal_mapping/campus_roles.json).
--   campus_role_activity  one row per PoR / club source row: what the student does in the role and the goal (and role)
--                         it points to. This is the reason shown with a suggestion.
--   interest_goal         one row per interests-sheet row: a hobby or ambition and the goal it points to.
--
-- Ids of PoR and interest rows use the career map's signal_id (D24), so they join kb.career_signal; the career tables
-- are not changed. Ranking is computed in code from v_campus_role_goal, never stored. Additive only.

CREATE TABLE kb.goal_l2 (
    l2_id            text PRIMARY KEY,           -- "l2_<slug of name>", fixed once issued
    name             text NOT NULL CHECK (btrim(name) <> ''),
    workbook_goal_id text,                       -- kb.workbook_goal id with the same name; null = pending_reference
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.goal_l3 (
    l3_id  text PRIMARY KEY,                     -- "l3_<slug of name>"
    name   text NOT NULL CHECK (btrim(name) <> ''),
    l2_id  text NOT NULL,                        -- natural key into kb.goal_l2
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.campus_role (
    role_id  text PRIMARY KEY,                   -- "por_<slug>" / "club_<slug>"
    name     text NOT NULL CHECK (btrim(name) <> ''),
    kind     text NOT NULL CHECK (kind IN ('por', 'club')),
    category text NOT NULL CHECK (category IN ('fest', 'student_body', 'hall', 'cell', 'club', 'sports', 'community',
                                               'competition')),
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.campus_role_activity (
    activity_id       text PRIMARY KEY,          -- PoR rows: the career map's signal_id; club rows: signal_id('club', ...)
    role_id           text NOT NULL,             -- natural key into kb.campus_role
    kind              text NOT NULL CHECK (kind IN ('por', 'club')),
    activity          text NOT NULL CHECK (btrim(activity) <> ''),   -- what the student does in the role
    source_text       text NOT NULL DEFAULT '',  -- the whole source cell(s), whitespace collapsed
    skill_practised   text NOT NULL DEFAULT '',  -- club rows
    career_to_explore text NOT NULL DEFAULT '',  -- PoR rows
    typical_work      text NOT NULL DEFAULT '',  -- PoR rows
    l2_id             text NOT NULL,
    l3_id             text,                      -- null where the source names no role (38 PoR rows)
    source_sheet      text NOT NULL DEFAULT '',
    source_row        integer,                   -- provenance only, never part of the key
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE TABLE kb.interest_goal (
    signal_id    text PRIMARY KEY,               -- the career map's signal_id for the same text
    kind         text NOT NULL CHECK (kind IN ('interest', 'ambition')),
    text         text NOT NULL CHECK (btrim(text) <> ''),
    l2_id        text NOT NULL,
    l3_id        text,
    source_sheet text NOT NULL DEFAULT '',
    source_row   integer,
    ord integer NOT NULL DEFAULT 0, extra jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_type text NOT NULL DEFAULT 'open_resource', source_url text, ingest_run_id bigint REFERENCES ingest.ingest_run,
    ingested_at timestamptz, as_of_semester text, origin text NOT NULL DEFAULT 'ingest',
    version integer NOT NULL DEFAULT 1, valid_from timestamptz NOT NULL DEFAULT now(), invalid_at timestamptz
);

CREATE INDEX goal_l3_l2 ON kb.goal_l3 (l2_id);
CREATE INDEX campus_role_activity_role ON kb.campus_role_activity (role_id);
CREATE INDEX campus_role_activity_goal ON kb.campus_role_activity (l2_id, l3_id);
CREATE INDEX interest_goal_goal ON kb.interest_goal (l2_id, l3_id);

SELECT admin.enable_history('kb', t) FROM unnest(ARRAY['goal_l2', 'goal_l3', 'campus_role', 'campus_role_activity',
    'interest_goal']) AS t;

-- What a suggestion reads: per role and goal (and role inside the goal, when the source gives one), how many
-- activities point there, and which. Live rows only. l3_id is null for activities that name no role.
CREATE VIEW kb.v_campus_role_goal AS
SELECT r.role_id, r.name AS role_name, r.kind, r.category,
       a.l2_id, g.name AS goal_name, g.workbook_goal_id,
       a.l3_id, l3.name AS goal_role_name,
       count(*) AS activities,
       jsonb_agg(a.activity_id ORDER BY a.ord) AS activity_ids
FROM kb.campus_role_activity a
JOIN kb.campus_role r ON r.role_id = a.role_id AND r.invalid_at IS NULL
JOIN kb.goal_l2 g ON g.l2_id = a.l2_id AND g.invalid_at IS NULL
LEFT JOIN kb.goal_l3 l3 ON l3.l3_id = a.l3_id AND l3.invalid_at IS NULL
WHERE a.invalid_at IS NULL
GROUP BY r.role_id, r.name, r.kind, r.category, a.l2_id, g.name, g.workbook_goal_id, a.l3_id, l3.name;

GRANT SELECT ON kb.goal_l2, kb.goal_l3, kb.campus_role, kb.campus_role_activity, kb.interest_goal,
                kb.v_campus_role_goal TO kb_reader;
