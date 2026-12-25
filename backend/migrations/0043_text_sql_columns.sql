-- 0043: column notes for text-to-SQL (orchestrator/retrieval/text_sql.py shows them next to each column).
--
--   Only where a column's meaning is not plain from its name and values, found by running real questions through
--   the model (2026-12-09): it read required = 1 as "compulsory", took MAX(grade) on letter grades, and read an
--   empty prerequisite text as "not returned". A note says what a value means, not how to query.
--
-- Additive only: comments, and only on columns that have none.

DO $$
DECLARE
    notes text[][] := ARRAY[
        ['kb', 'v_semester_course', 'section',
         'COMPULSORY: a course every student of the programme takes that semester. ELECTIVE: one of the candidate '
         'courses for an elective slot (the student takes "required" of them). CHOICE: one of a small set to pick from.'],
        ['kb', 'v_semester_course', 'required',
         'How many courses of this slot the student takes; on ELECTIVE and CHOICE rows it is not a "compulsory" flag.'],
        ['kb', 'v_semester_course', 'candidates', 'How many candidate courses this slot has.'],
        ['kb', 'v_semester_course', 'semester', 'Semester number in the programme, 1 to 8 (year 1 ODD = 1, year 1 EVEN = 2, ...).'],
        ['kb', 'v_semester_course', 'term_alias', 'The term as YYYY-ODD / YYYY-EVEN, the same form as a student''s current_term.'],
        ['kb', 'v_semester_course', 'label', 'Name of the elective slot (DE-2, OE-1, ...); empty on compulsory rows.'],
        ['kb', 'v_course_card', 'prereq_text', 'The prerequisites as the catalogue words them; empty when it states none.'],
        ['kb', 'v_course_card', 'prereq_none_stated', 'true when the catalogue says the course has no prerequisites.'],
        ['kb', 'v_course_card', 'course_type', 'The slot the course counts for in its own programme (DC, DE, ESO, HSS, IC, SCHEME).'],
        ['kb', 'v_course_card', 'offered_in', 'Semester parities it runs in, e.g. ["ODD"], ["EVEN"] or both.'],
        ['kb', 'v_goal', 'requirements', 'Skills the goal needs: [{skill_id, essential, target_level}]; skill_id joins kb.v_skill for the name.'],
        ['kb', 'v_course_skill', 'weight', 'How much of the course builds the skill, 0 to 1.'],
        ['student', 'my_course_record', 'grade',
         'Letter grade, best first: A*, A, B+, B, C+, C, D+, D; S = satisfactory (pass, no grade); empty while '
         'current. Letters do not sort by merit as text.'],
        ['student', 'my_course_record', 'status', 'completed, current (this term) or backlog (failed, to repeat).'],
        ['student', 'my_mastery', 'p_mastery', 'Estimated probability the student has mastered the skill, 0 to 1.']];
    i int;
    rel regclass;
BEGIN
    FOR i IN 1 .. array_length(notes, 1) LOOP
        -- nested, not AND: PL/pgSQL does not promise to skip the regclass cast of a view that does not exist
        IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = notes[i][1]
                   AND table_name = notes[i][2] AND column_name = notes[i][3]) THEN
            rel := format('%I.%I', notes[i][1], notes[i][2])::regclass;
            IF col_description(rel, (SELECT attnum FROM pg_attribute WHERE attrelid = rel AND attname = notes[i][3]))
               IS NULL THEN
                EXECUTE format('COMMENT ON COLUMN %I.%I.%I IS %L', notes[i][1], notes[i][2], notes[i][3], notes[i][4]);
            END IF;
        END IF;
    END LOOP;
END $$;
