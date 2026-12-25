-- 0042: text-to-SQL retrieval (orchestrator/retrieval/text_sql.py).
--
--   The chat model writes one SELECT; code checks it and runs it as the NOLOGIN role kb_sql inside a read-only
--   transaction that is always rolled back. kb_sql may read every view in kb (now and later) and, of student data,
--   only the student.my_* views below, which show the rows of the student whose id the session put in
--   app.student_id. So a query can never read another student's record, whatever it says.
--
--   The view comments are what the model reads about each view (with its columns and the values found in the data);
--   they say what a row is, not how to query it.
--
-- Additive only.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kb_sql') THEN
        CREATE ROLE kb_sql NOLOGIN;
    END IF;
END $$;
-- the chat connection switches to kb_sql with SET LOCAL ROLE, so its own login must be a member
DO $$ BEGIN EXECUTE format('GRANT kb_sql TO %I', current_user); END $$;

GRANT USAGE ON SCHEMA kb, student TO kb_sql;

DO $$
DECLARE v record;
BEGIN
    FOR v IN SELECT viewname FROM pg_views WHERE schemaname = 'kb' LOOP
        EXECUTE format('GRANT SELECT ON kb.%I TO kb_sql', v.viewname);
    END LOOP;
END $$;
-- views added to kb later are readable at once (the checker still allows only views, never base tables)
ALTER DEFAULT PRIVILEGES IN SCHEMA kb GRANT SELECT ON TABLES TO kb_sql;

-- ---------------------------------------------------------------- the session's own student
-- security_barrier: the student filter runs before any condition of the model's query
DO $$
DECLARE
    pairs text[][] := ARRAY[
        ['my_profile', 'v_profile',
         'The student you are talking to: programme, year of study, current term, CPI, terms remaining.'],
        ['my_course_record', 'v_course_record',
         'The student''s own courses: status (completed, current, backlog), code, term, grade, evidence strength.'],
        ['my_mastery', 'v_mastery',
         'The student''s own skill mastery: skill_id (join kb.v_skill), p_mastery 0-1, level estimate.'],
        ['my_active_goal', 'v_active_goal',
         'The student''s current goals: profile_ref (join kb.v_goal.goal_id), stream, target_date.'],
        ['my_semester_course', 'v_student_semester_course',
         'The programme template rows for the student''s current semester (kb.v_semester_course for their '
         'programme, semester and cohort).']];
    i int;
BEGIN
    FOR i IN 1 .. array_length(pairs, 1) LOOP
        IF to_regclass('student.' || pairs[i][2]) IS NOT NULL THEN
            EXECUTE format('CREATE OR REPLACE VIEW student.%I WITH (security_barrier) AS SELECT * FROM student.%I '
                           'WHERE student_id = current_setting(''app.student_id'', true)', pairs[i][1], pairs[i][2]);
            EXECUTE format('COMMENT ON VIEW student.%I IS %L', pairs[i][1], pairs[i][3]);
            EXECUTE format('GRANT SELECT ON student.%I TO kb_sql', pairs[i][1]);
        END IF;
    END LOOP;
END $$;

-- ---------------------------------------------------------------- what a row of each kb view is
-- only views that have no comment yet; a view that does not exist here is skipped
DO $$
DECLARE
    notes text[][] := ARRAY[
        ['v_course_card', 'One row per course, catalogue and planner data merged: code, title, dept, credits, ltp '
         '(lecture-tutorial-practical), content (syllabus text), topics, prerequisites as written (prereq_text) and as '
         'links (prereq_edges: [{code, group, expression}]), course_type (the slot it counts for), offered_in.'],
        ['v_course_skill', 'Which skills a course teaches: course_code (kb.v_course_card.code), skill_id '
         '(kb.v_skill), weight, basis and status of the link.'],
        ['v_skill', 'One row per skill: skill_id, name, kind, domain, aliases.'],
        ['v_topic', 'One row per topic of a course or goal roadmap: owner_kind (course or goal), owner_id, title, '
         'teaches (the skills it builds).'],
        ['v_goal', 'One row per goal (career or exam aim): goal_id, name, family, requirements (skills with '
         'target_level and essential true/false), tags.'],
        ['v_goal_path', 'The ordered roadmap of topics for a goal: goal_id, topic_id, code, title, waves (order).'],
        ['v_career', 'One row per career: career_id, name, base role, levels, description.'],
        ['v_career_signal', 'Evidence lines about a career (what employers ask for): career_id, kind, text.'],
        ['v_role_track', 'Placement tracks (job families): track, example roles and companies, the goals they map '
         'to, skills, interview rounds, recruiting cycles.'],
        ['v_track_insight', 'Claims about a placement track: track_id, kind, text, companies, claim strength.'],
        ['v_campus_role_goal', 'Campus roles (clubs, posts) and the goals and activities they lead to.'],
        ['v_resource', 'Study resources (lecture series, books, courses): title, provider, format, url, covers '
         '(what it covers), credit_eligible.'],
        ['v_practice_item', 'Practice and quiz items: title, type, difficulty, time limit, topic_ids, skills.'],
        ['v_opportunity', 'Opportunities (hackathons, competitions, internships, clubs, projects): title, kind, '
         'date, tags, skills.'],
        ['v_faculty', 'Faculty (anonymised ids): unit_code (department), title, research topics and text. '
         'Which instructor teaches which course is not stored.'],
        ['v_unit_coverage', 'Per department: its faculty counts and research coverage.'],
        ['v_lecture_skill_hours', 'Lecture videos mapped to skills: skill_id, course and lecture, duration_s, '
         'video_hours.']];
    i int;
BEGIN
    FOR i IN 1 .. array_length(notes, 1) LOOP
        -- nested, not AND: PL/pgSQL does not promise to skip the regclass cast of a view that does not exist
        IF to_regclass('kb.' || notes[i][1]) IS NOT NULL THEN
            IF obj_description(('kb.' || notes[i][1])::regclass, 'pg_class') IS NULL THEN
                EXECUTE format('COMMENT ON VIEW kb.%I IS %L', notes[i][1], notes[i][2]);
            END IF;
        END IF;
    END LOOP;
END $$;
