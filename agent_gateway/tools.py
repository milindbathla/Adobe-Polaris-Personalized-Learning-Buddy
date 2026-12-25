"""Tool definitions for the assessment agent, the recommendation system and the bridge between them."""
from __future__ import annotations

from typing import Any, Callable

from assessment_agent.service import AssessmentService
from assessment_agent.taxonomy import ASSESSMENT_TYPES, FORMATS
from recommendation_system.src.replan import EVENT_STAGES
from recommendation_system.src.service import RecommendationService

from .bridge import AssessmentRecommendationBridge, PlanCalendarBridge
from .registry import Tool, ToolError, ToolRegistry, obj

S = {"type": "string"}
I = {"type": "integer"}
B = {"type": "boolean"}
NOW = {"type": "string", "description": "ISO-8601 datetime used as 'now' (default: server time)"}
SID = {"type": "string", "description": "student id (letters, digits, _ . : -)"}
AT = {"type": "string", "enum": sorted(ASSESSMENT_TYPES)}
# Skills are the recommender's ids (sk_* engine, nc_* non-course, cs_* course skills; D33): hundreds of them, so a
# pattern, not an enum. assessment.list_skills finds them; an unknown id is refused by the service.
SKILL = {"type": "string", "pattern": "^(sk|nc|cs)_[a-z0-9_]+$",
         "description": "skill-catalogue id, e.g. sk_heat_transfer (see assessment.list_skills)"}


def _llm(fn: Callable[[], Any]) -> Any:
    """LLM-backed handlers: a missing model/key is a configuration error, not a crash."""
    try:
        return fn()
    except RuntimeError as e:
        if "LLM_MODEL" in str(e) or "LLM_API_KEY" in str(e):
            raise ToolError("LLM_NOT_CONFIGURED", f"{e} Set LLM_MODELS / LLM_API_KEYS on the server.") from e
        raise


def register_assessment(reg: ToolRegistry, svc: AssessmentService) -> None:
    add = reg.add
    tag = ["assessment"]
    add(Tool("assessment.capabilities", "List skills, formats, assessment types (Bloom range, length, time budget, "
             "default serving rule), goals and courses this assessment service supports, and whether an LLM and "
             "server-side code execution are configured. Call first.", obj({}), lambda a: svc.capabilities(),
             tags=tag))
    add(Tool("assessment.get_course", "Syllabus topics, credits, prerequisite and reference books of one course in "
             "the knowledge base (topic-level; course notes are private).", obj({"course_code": S}, ["course_code"]),
             lambda a: svc.course(a["course_code"]), tags=tag))
    add(Tool("assessment.search_topics", "Syllabus topics matching typed words, across the KB's courses (no model): course, "
             "the exact topic, and the skill it builds. `prefer` (course codes) ranks the student's courses first. A "
             "quiz on a hit is built with course_code and topics=[topic].",
             obj({"query": S, "prefer": {"type": "array", "items": S}, "limit": I}, ["query"]),
             lambda a: svc.search_topics(a["query"], a.get("prefer"), a.get("limit", 12)), tags=tag))
    add(Tool("assessment.register_student", "Start the assessment engine's state for a student of the shared "
             "student record (programme, goals, recommender mastery and grades are read from there; survey answers "
             "arrive through onboarding). Computes the pooled per-skill priors. Fails with NOT_FOUND for a student "
             "the shared record lacks, and ALREADY_EXISTS unless overwrite=true (overwrite restarts the state from "
             "the priors). Optional: every other assessment call works for a student of the shared record.",
             obj({"student_id": SID, "profile": {"type": "object", "description": "ignored (kept for old "
                                                                                     "clients)"},
                  "overwrite": B}, ["student_id"]),
             lambda a: svc.register_student(a["student_id"], a.get("profile"), bool(a.get("overwrite"))),
             mutates=True, tags=tag))
    add(Tool("assessment.list_skills", "Skills the assessment engine tests (the recommender's skill catalogue): "
             "filter by a name fragment, kind (HARD engine skill | NONCOURSE goal-workbook skill | COURSE course "
             "skill), a goal (with its target 1-3) or a course.",
             obj({"query": S, "kind": {"type": "string", "enum": ["HARD", "NONCOURSE", "COURSE"]}, "goal": S,
                  "course_code": S, "limit": I}),
             lambda a: svc.list_skills(a.get("query", ""), a.get("kind"), a.get("goal"), a.get("course_code"),
                                       a.get("limit", 50)), tags=tag))
    add(Tool("assessment.list_goals", "Goals in the catalogue (the recommender's goal profiles) with their skill "
             "counts.", obj({"query": S}), lambda a: svc.list_goals(a.get("query", "")), tags=tag))
    add(Tool("assessment.get_student", "Profile summary, per-skill priors (with their evidence sources), goal gaps "
             "and the student's assessment sessions.", obj({"student_id": SID}, ["student_id"]),
             lambda a: svc.get_student(a["student_id"]), tags=tag))
    add(Tool("assessment.get_signals", "Current mastery signals per skill: BKT P(L), Elo theta, p_next, Bloom-band "
             "mastery and gate status, calibration (bias, Brier, confident errors), accuracy margin, fluency, "
             "wheel-spin, misconception tags, half-life / recall; plus layer error rates and goal readiness.",
             obj({"student_id": SID, "now": NOW}, ["student_id"]),
             lambda a: svc.get_signals(a["student_id"], a.get("now")), tags=tag))
    add(Tool("assessment.teachback_needs", "Skills a teach-back (explain it out loud, judged by the LLM against a "
             "rubric) would help most, ranked, each with the rule and a one-line reason. Read-only. To start one, "
             "open the web page /quiz/teachback/t-<COURSE>; its answers move mastery like quiz answers.",
             obj({"student_id": SID, "skills": {"type": "array", "items": SKILL}, "now": NOW}, ["student_id"]),
             lambda a: svc.teachback_needs(a["student_id"], a.get("skills"), a.get("now")), tags=tag))
    add(Tool("assessment.record_external_evidence", "Apply evidence another engine produced (a teach-back session, "
             "D52) to the student's mastery: per item, BKT P(L), theta and the Bloom band's mastery move with score y "
             "at weight w, and the item counts as one scored outcome. Idempotent per (source, evidence_id): an id "
             "already applied is returned as duplicate and changes nothing. A student of the shared record with no "
             "engine state gets one from the priors. Fails with UNKNOWN_SKILL for a skill outside the catalogue.",
             obj({"student_id": SID, "source": S,
                  "items": {"type": "array", "items": obj({
                      "evidence_id": S, "skill_id": SKILL, "y": {"type": "number"}, "w": {"type": "number"},
                      "bloom_level": I, "observed_at": S, "detail": {"type": "object"}},
                      ["evidence_id", "skill_id", "y", "w"])},
                  "now": NOW}, ["student_id", "source", "items"]),
             lambda a: svc.record_external_evidence(a["student_id"], a["source"], a["items"], a.get("now")),
             mutates=True, tags=tag))
    add(Tool("assessment.build_blueprint", "Deterministic: decide WHAT to test. Either from the student's gaps "
             "(assessment_type [+ skills, n_items]) or from explicit cells [{skill, bloom_level, format, "
             "course_code?, topics?, count?, difficulty_band?, reason?}]. Assigns one syllabus topic per slot "
             "(least-used first). Returns slots to pass to assessment.generate_items. No LLM.",
             obj({"student_id": SID, "assessment_type": AT,
                  "cells": {"type": "array", "items": obj({
                      "skill": SKILL, "bloom_level": I,
                      "format": {"type": "string", "enum": list(FORMATS)}, "course_code": S,
                      "topics": {"type": "array", "items": S}, "count": I,
                      "difficulty_band": {"type": "string", "enum": ["easy", "medium", "hard"]}, "reason": S},
                      ["skill", "bloom_level", "format"])},
                  "skills": {"type": "array", "items": SKILL},
                  "n_items": I}, ["student_id", "assessment_type"]),
             lambda a: svc.build_blueprint(a["student_id"], a["assessment_type"], a.get("cells"), a.get("skills"),
                                           a.get("n_items")), tags=tag))
    add(Tool("assessment.generate_items", "Start a BACKGROUND job that writes one question per blueprint slot as a "
             "variant of the question-bank questions on its topic; a second model answers each one blind and only "
             "questions it agrees with are kept (one rewrite on a disagreement). A topic with no bank question gets "
             "none. Returns job_id at once; poll assessment.get_job.",
             obj({"student_id": SID, "slots": {"type": "array", "items": {"type": "object"}}},
                 ["student_id", "slots"]),
             lambda a: _llm(lambda: svc.generate_items(a["student_id"], a["slots"])),
             mutates=True, slow=True, tags=tag))
    add(Tool("assessment.get_job", "Status of a generation job: queued | running | done | failed, progress, and the "
             "validated / rejected item ids.", obj({"job_id": S}, ["job_id"]), lambda a: svc.get_job(a["job_id"]),
             tags=tag))
    add(Tool("assessment.list_items", "List bank items (default: validated) filtered by student, status, skill, "
             "course or assessment type.",
             obj({"student_id": SID, "status": {"type": "string", "enum": ["validated", "rejected"]},
                  "skill": SKILL, "course_code": S, "assessment_type": AT,
                  "limit": I, "topic": {"type": "string", "description": "one syllabus line (exact)"}}),
             lambda a: svc.list_items(a.get("student_id"), a.get("status", "validated"), a.get("skill"),
                                      a.get("course_code"), a.get("assessment_type"), a.get("limit", 100),
                                      topic=a.get("topic")),
             tags=tag))
    add(Tool("assessment.get_item", "One item. Default is the STUDENT view (no keys, tags, tests or rationales), "
             "safe to show a student. include_key=true returns the full record with validator verdicts and "
             "traceability (course, topic, textbook, prompt version) for reviewers and agents only.",
             obj({"item_id": S, "include_key": B}, ["item_id"]),
             lambda a: svc.get_item(a["item_id"], bool(a.get("include_key"))), tags=tag))
    add(Tool("assessment.start_session", "Start an assessment session over validated items. serve: adaptive "
             "(warm-up CAT: max-information selection, SE / estimate-stopped rules), until_gate (practice: stop "
             "when the mastery gate passes or wheel-spin), fixed (checkpoint / review). Returns expected score +/- "
             "margin to show before a checkpoint.",
             obj({"student_id": SID, "assessment_type": AT, "item_ids": {"type": "array", "items": S},
                  "serve": {"type": "string", "enum": ["adaptive", "until_gate", "fixed"]},
                  "min_items": I, "max_items": I, "skill": SKILL},
                 ["student_id", "assessment_type", "item_ids"]),
             lambda a: svc.start_session(a["student_id"], a["assessment_type"], a["item_ids"], a.get("serve"),
                                         a.get("min_items"), a.get("max_items"), a.get("skill")),
             mutates=True, tags=tag))
    add(Tool("assessment.next_item", "Serve the next item of a session (student view + predicted accuracy p_hat), "
             "or done=true with the stop reason. Calling again before submitting returns the same item.",
             obj({"student_id": SID, "session_id": S}, ["student_id", "session_id"]),
             lambda a: svc.next_item(a["student_id"], a["session_id"]), mutates=True, tags=tag))
    add(Tool("assessment.submit_attempt", "Grade the student's answer to the served item and update every signal. "
             "submission: mcq {option_chosen}; numeric {answer_value, answer_unit?}; staged {stage_answers, "
             "answer_value?}; code {code} or {test_results} from your own sandbox; short_text / rubric_task "
             "{answer_raw, scratchpad?} (LLM judge, twice). Always: response_time_s (or t_shown + t_submitted), "
             "confidence 1-3, hints_requested. Returns score, evidence weight, failure layer, misconception, "
             "per-skill updates, feedback (correct answer + explanation) and whether to continue.",
             obj({"student_id": SID, "session_id": S, "item_id": S, "submission": {"type": "object"}},
                 ["student_id", "session_id", "item_id", "submission"]),
             lambda a: _llm(lambda: svc.submit_attempt(a["student_id"], a["session_id"], a["item_id"],
                                                       a["submission"])), mutates=True, tags=tag))
    add(Tool("assessment.finish_session", "Close a session (also valid early) and get the result: actual vs "
             "expected score, learning gain (declared only if its CI is above 0), response-time effort, layer "
             "error rates, checkpoint outcome (strong/weak), goal readiness and the touched skills' signals. Also "
             "pushes the session's evidence to the recommender (evidence_push: replans above the minimum items).",
             obj({"student_id": SID, "session_id": S}, ["student_id", "session_id"]),
             lambda a: svc.finish_session(a["student_id"], a["session_id"]), mutates=True, tags=tag))
    add(Tool("assessment.get_session", "Full session record: pool, served order, every attempt with raw evidence, "
             "computed fields, judge verdicts and quotes.", obj({"student_id": SID, "session_id": S},
                                                               ["student_id", "session_id"]),
             lambda a: svc.get_session(a["student_id"], a["session_id"]), tags=tag))
    add(Tool("assessment.run_samples", "Stateless: run a student's code (Python, C, C++ or R) against a code item's visible sample "
             "tests in the local sandbox and return each output. Does not grade or change any signal.",
             obj({"item_id": S, "code": S, "language": {"type": "string", "enum": ["python", "c", "cpp", "r"]}},
                 ["item_id", "code"]),
             lambda a: svc.run_samples(a["item_id"], a["code"], a.get("language", "python")), tags=tag))
    add(Tool("assessment.grade_open_answer", "Stateless: judge an open answer against an item's rubric (two "
             "temperature-0 runs, verbatim quotes required, injection-resistant). Does not change any signal.",
             obj({"item_id": S, "answer": S, "scratchpad": S}, ["item_id", "answer"]),
             lambda a: _llm(lambda: svc.grade_open_answer(a["item_id"], a["answer"], a.get("scratchpad", ""))),
             slow=True, tags=tag))


def register_recommendation(reg: ToolRegistry, svc: RecommendationService) -> None:
    add = reg.add
    tag = ["recommendation"]
    add(Tool("recommendation.catalogue", "KB lookups: goals (goal templates and their skill requirements), "
             "skills, courses, events (which replan stages each change event reruns), or programme (its length in terms).",
             obj({"what": {"type": "string", "enum": ["goals", "skills", "courses", "events", "programme", "resources"]}}, ["what"]),
             lambda a: svc.catalogue(a["what"]), tags=tag))
    add(Tool("recommendation.list_students", "Students with recommendation data.", obj({}),
             lambda a: svc.list_students(), tags=tag))
    add(Tool("recommendation.replan", "Run the planner for a change event and commit a new validated plan version "
             "(multi-semester course plan + a study schedule to the goal's deadline, its next 2 weeks synced to the calendar). Reruns only the stages "
             "the event invalidates. dry_run=true previews without writing. When the calendar object is connected, a "
             "committed plan's study blocks are synced into it automatically (result.calendar_sync). Returns plan, "
             "validation (7 structural checks + the UG-rulebook verifier with its refine-loop log) and a "
             "plain-English diff. Use event=calendar.changed after the student's calendar changed.",
             obj({"student_id": SID, "event": {"type": "string", "enum": sorted(EVENT_STAGES)}, "now": NOW,
                  "dry_run": B, "include_plan": B}, ["student_id", "event"]),
             lambda a: svc.replan(a["student_id"], a["event"], a.get("now"), bool(a.get("dry_run")),
                                  a.get("include_plan", True)), mutates=True, tags=tag))
    add(Tool("recommendation.get_plan", "Current (or a given version of) the student's plan; part = all | "
             "semester | weekly.",
             obj({"student_id": SID, "version": I, "part": {"type": "string", "enum": ["all", "semester", "weekly"]}},
                 ["student_id"]),
             lambda a: svc.get_plan(a["student_id"], a.get("version"), a.get("part", "all")), tags=tag))
    add(Tool("recommendation.list_plans", "All plan versions with trigger and bi-temporal validity.",
             obj({"student_id": SID}, ["student_id"]), lambda a: svc.list_plans(a["student_id"]), tags=tag))
    add(Tool("recommendation.explain_item", "Why an item is in the plan: weekly item (by rec_id / ref_id / "
             "event_id) or semester course (by code), with its reason trace and rule ids.",
             obj({"student_id": SID, "rec_id": S, "version": I}, ["student_id", "rec_id"]),
             lambda a: svc.explain_item(a["student_id"], a["rec_id"], a.get("version")), tags=tag))
    add(Tool("recommendation.get_gaps", "Weighted skill gaps between the student's mastery and their goals / "
             "graduation requirements, largest first.", obj({"student_id": SID}, ["student_id"]),
             lambda a: svc.get_gaps(a["student_id"]), tags=tag))
    add(Tool("recommendation.get_skill_progress", "The student's committed skills, each with its topics: topic "
             "mastery (from questions only) and completed or not; per skill, topics completed out of total and the "
             "skill's mastery; and hours_left per topic and skill: the study hours still to do (answers \"how many hours of X "
             "are left\"; lecture-video hours in the knowledge base are not that).", obj({"student_id": SID}, ["student_id"]),
             lambda a: svc.get_skill_progress(a["student_id"]), tags=tag))
    add(Tool("recommendation.hours_options", "Does the weekly plan fit the student's study hours? If not, re-plans at "
             "a few larger weekly budgets and returns the smallest that clears every deadline clash "
             "(smallest_fit_hours, null if none within the limit). Read only; changing the hours is update_preferences.",
             obj({"student_id": SID, "now": NOW}, ["student_id"]),
             lambda a: svc.hours_options(a["student_id"], a.get("now")), tags=tag))
    add(Tool("recommendation.skill_suggestions", "Skills the student can add to their plan now: below target, not "
             "planned yet and with the prerequisite topics met. An empty list means there are no more.",
             obj({"student_id": SID}, ["student_id"]),
             lambda a: svc.skill_suggestions(a["student_id"]), tags=tag))
    add(Tool("recommendation.elective_options", "Electives that close the student's goal-skill gaps, grouped by "
             "the slot each fills FOR THIS STUDENT: DE (department elective, own department) and OE (open elective, "
             "another department), with credits left per slot, eligibility (missing prerequisites), offered terms "
             "and the goal skills each builds. slot DE | OE limits the groups; topic (e.g. 'machine learning') "
             "keeps courses about it. Read only.",
             obj({"student_id": SID, "slot": {"type": "string", "enum": ["DE", "OE", "ANY"]}, "topic": S,
                  "limit": I}, ["student_id"]),
             lambda a: svc.elective_options(a["student_id"], a.get("slot"), a.get("topic"), int(a.get("limit") or 6)),
             tags=tag))
    add(Tool("recommendation.revert_plan", "Undo a replan: make an earlier plan version current again (committed as a new "
             "version with trigger REVERT after validation against the student's current state; refused if it no "
             "longer passes the rules). Synced to the calendar.",
             obj({"student_id": SID, "to_version": I, "now": NOW}, ["student_id", "to_version"]),
             lambda a: svc.revert_plan(a["student_id"], a["to_version"], a.get("now")), mutates=True, tags=tag))
    add(Tool("recommendation.get_record", "The student's academic record as the planner holds it: completed "
             "courses (grade, term, credits, evidence strength), current courses and credits still to fill per slot.",
             obj({"student_id": SID}, ["student_id"]), lambda a: svc.get_record(a["student_id"]), tags=tag))
    add(Tool("recommendation.switch_goal", "Bi-temporal goal switch (closes the current primary goal, opens the new "
             "one), validated against the KB before any write. Only the goal is written: no replan (plan it with "
             "recommendation.replan event=goal.changed when the student asks).",
             obj({"student_id": SID, "new_profile_ref": S, "new_goal_id": S, "target_date": S, "now": NOW},
                 ["student_id", "new_profile_ref", "new_goal_id", "target_date"]),
             lambda a: svc.switch_goal(a["student_id"], a["new_profile_ref"], a["new_goal_id"], a["target_date"],
                                       a.get("now")), mutates=True, tags=tag))
    add(Tool("recommendation.record_evidence", "Merge mastery updates (skills {id: {p_mastery, "
             "has_theory, has_practice}}, topics {id: {p_mastery, recent_fail, in_progress}}, evidence [{evidence_id, "
             "skill_id, topic_id, correct, total}]) and replan with evidence.recorded. Ids are the KB's (sk_dsa, "
             "t_graph_algos; see recommendation.catalogue); unknown ids are refused with the closest valid ones. "
             "evidence_id is optional (generated if omitted); re-sent ids are ignored (idempotent). Check "
             "evidence_added in the result.",
             obj({"student_id": SID, "skills": {"type": "object"}, "topics": {"type": "object"},
                  "evidence": {"type": "array", "items": {"type": "object"}}, "now": NOW, "replan": B,
                  "source": S}, ["student_id"]),
             lambda a: svc.record_evidence(a["student_id"], a.get("skills"), a.get("topics"), a.get("evidence"),
                                           a.get("now"), a.get("replan", True), a.get("source", "external")),
             mutates=True, tags=tag))
    add(Tool("recommendation.update_preferences", "Change study preferences (hours_per_week, study_windows, "
             "format_weights, max_item_minutes, timezone, goal_hours, excluded_subjects, excluded_skills, "
             "excluded_depts, focus_skills), reject / un-reject recommended items, mark items "
             "completed; then replan with preferences.changed. study_windows is a list of {days, start, end} "
             "(days 0 = Monday ... 6 = Sunday, times HH:MM) and replaces the whole list, so each window carries its "
             "own days (\"weekdays 18:00-21:00 and Sunday 07:00-10:00\" is two windows).",
             obj({"student_id": SID, "patch": {"type": "object"}, "reject_items": {"type": "array", "items": S},
                  "unreject_items": {"type": "array", "items": S}, "completed_items": {"type": "array", "items": S},
                  "now": NOW, "replan": B}, ["student_id"]),
             lambda a: svc.update_preferences(a["student_id"], a.get("patch") or {}, a.get("reject_items"),
                                              a.get("unreject_items"), a.get("completed_items"), a.get("now"),
                                              a.get("replan", True)), mutates=True, tags=tag))

    add(Tool("recommendation.list_materials", "The study material for a study block's topic, best first for this "
             "student (their format preference): the one the block shows (current) and the others it can be swapped "
             "for. topic_id = the study event's links.topic_ids[0].",
             obj({"student_id": SID, "topic_id": S}, ["student_id", "topic_id"]),
             lambda a: svc.list_materials(a["student_id"], a["topic_id"]), tags=tag))
    add(Tool("recommendation.swap_material", "Show another material for a block's topic: to_ref_id must be one of "
             "list_materials' alternatives. The week is not rebuilt. One card.",
             obj({"student_id": SID, "topic_id": S, "to_ref_id": S}, ["student_id", "topic_id", "to_ref_id"]),
             lambda a: svc.swap_material(a["student_id"], a["topic_id"], a["to_ref_id"]),
             mutates=True, tags=tag))

    add(Tool("recommendation.rating_topics", "After the student has chosen a goal: the topics to ask them to rate "
             "0 (never seen it) to 5 (very confident), per goal skill. It leaves out skills a grade or quiz already "
             "covers and topics of courses they are taking now. Needs a goal (GOAL_NEEDED).",
             obj({"student_id": SID}, ["student_id"]), lambda a: svc.rating_topics(a["student_id"]), tags=tag))
    add(Tool("recommendation.rate_topics", "Save the student's own 0-5 ratings of topics ({topic_id, rating}) as "
             "their starting mastery, then replan with evidence.recorded. Only questions move mastery after this.",
             obj({"student_id": SID, "ratings": {"type": "array", "items": {"type": "object"}}, "now": NOW,
                  "replan": B}, ["student_id", "ratings"]),
             lambda a: svc.rate_topics(a["student_id"], a["ratings"], a.get("now"), a.get("replan", True)),
             mutates=True, tags=tag))
    add(Tool("recommendation.choose_optional_skills", "Which of their goals' optional skills (rating_topics' "
             "`optional`) the student wants to work on. The picked ones join the goal at full weight; the optional "
             "skills not picked leave the plan. Picking none is allowed. Then replan with goal.changed.",
             obj({"student_id": SID, "skill_ids": {"type": "array", "items": S}, "now": NOW, "replan": B},
                 ["student_id", "skill_ids"]),
             lambda a: svc.choose_optional_skills(a["student_id"], a["skill_ids"], a.get("now"), a.get("replan", True)),
             mutates=True, tags=tag))
    add(Tool("recommendation.update_record", "Record academic results the office has published: passed courses "
             "[{code, grade, term}], failed courses [{code, failed_term}] (become backlogs, re-planned at their next "
             "offering), clear_backlogs [codes], this term's registrations current_courses [codes], the new cpi. "
             "Course codes are checked against the KB. Results for courses registered THIS term are only accepted "
             "at term end with close_term=true, which also rolls the profile to the next term (current_courses = "
             "the next term's registrations, default none). Replans with profile.changed. dry_run=true saves nothing and "
             "returns the replan (PlanDiff) the change would cause. student_change=true marks current_courses as the "
             "student's own add or drop: it is refused when a registration rule fails.",
             obj({"student_id": SID, "completed": {"type": "array", "items": {"type": "object"}},
                  "backlogs": {"type": "array", "items": {"type": "object"}},
                  "clear_backlogs": {"type": "array", "items": S}, "current_courses": {"type": "array", "items": S},
                  "cpi": {"type": "number"}, "close_term": B, "now": NOW, "replan": B, "dry_run": B,
                  "student_change": B}, ["student_id"]),
             lambda a: svc.update_record(a["student_id"], a.get("completed"), a.get("backlogs"),
                                         a.get("clear_backlogs"), a.get("current_courses"), a.get("cpi"),
                                         a.get("now"), a.get("replan", True), bool(a.get("close_term")),
                                         bool(a.get("dry_run")), bool(a.get("student_change"))),
             mutates=True, tags=tag))
    add(Tool("recommendation.confirm_courses", "Record that the student has taken up courses [{code, term}] for a "
             "later term (the next semester). Every skill those courses teach joins the student's skill set dated "
             "to that term, including skills no goal asked for, and the plan is rebuilt (skill_set.changed). This "
             "term's registrations are update_record's current_courses, not this.",
             obj({"student_id": SID, "courses": {"type": "array", "items": {"type": "object"}}, "now": NOW,
                  "replan": B}, ["student_id", "courses"]),
             lambda a: svc.confirm_courses(a["student_id"], a.get("courses") or [], a.get("now"),
                                           a.get("replan", True)),
             mutates=True, tags=tag))
    add(Tool("recommendation.add_short_goal", "Add a short-term goal: a bucket of skills with a deadline "
             "(YYYY-MM-DD). Its topics are planned at their prep hours until the goal is closed. The skills are the "
             "ones the student picks [{skill_id, target_level}], or a course's skills (course_code). Exam prep is "
             "this goal with the exam date as the deadline: a calendar exam creates it by itself, so call this for "
             "exam prep only to narrow it to the skills an exam covers. The same goal_id again updates the goal. "
             "Use it when the student wants to learn or get good at some skills by a date or in a few weeks; work "
             "the date out from now.",
             obj({"student_id": SID, "goal_id": S, "skills": {"type": "array", "items": {"type": "object"}},
                  "course_code": S, "target_date": S, "now": NOW, "replan": B}, ["student_id", "goal_id", "target_date"]),
             lambda a: svc.add_short_goal(a["student_id"], a["goal_id"], a.get("skills"), a["target_date"], a.get("now"),
                                          a.get("replan", True), a.get("course_code")),
             mutates=True, tags=tag))
    add(Tool("recommendation.set_pins", "Replace the student's course pins [{code, term}] (courses they locked "
             "into a term) and replan. Each pin is placed as a hard choice; pins the plan cannot hold (completed, "
             "not offered that term, current-term registration closed, infeasible together) come back in "
             "unplaced_pins with a reason.",
             obj({"student_id": SID, "pins": {"type": "array", "items": {"type": "object"}}, "now": NOW,
                  "replan": B}, ["student_id", "pins"]),
             lambda a: svc.set_pins(a["student_id"], a["pins"], a.get("now"), a.get("replan", True)),
             mutates=True, tags=tag))
    add(Tool("recommendation.get_rulebook", "The compiled UG Manual rulebook the plan verifier enforces: "
             "lint report, credit parameters and every rule (text, formula, hard/soft, weight, manual section, "
             "status COMPILED / UNFORMALIZED / DISABLED, data it needs). Filter by rule_id or status.",
             obj({"rule_id": S, "status": S}), lambda a: svc.get_rulebook(a.get("rule_id"), a.get("status")),
             tags=tag))
    add(Tool("recommendation.check_plan_rules", "Verify the student's current (or a given) plan against the UG "
             "rulebook, optionally after hypothetical edits [{op: add|remove|move, code, term}]. Read-only. Returns "
             "feasible, each violation with its witness, manual citation and suggested repair, the soft-rule "
             "penalty, and rules the data could not judge (NOT_EVALUATED, never counted as passed).",
             obj({"student_id": SID, "version": I, "edits": {"type": "array", "items": {"type": "object"}},
                  "rule_ids": {"type": "array", "items": S}, "include_passed": B}, ["student_id"]),
             lambda a: svc.check_plan_rules(a["student_id"], a.get("version"), a.get("edits"), a.get("rule_ids"),
                                            bool(a.get("include_passed"))), tags=tag))
    add(Tool("recommendation.set_rule_settings", "Per-student strictness for SOFT UG rules: {rule_id: {weight: "
             "0-100 (0 = off), treat_as_hard: bool}}; null removes a setting. Hard rules are refused: only an SUGC "
             "waiver lifts them. Replans with profile.changed.",
             obj({"student_id": SID, "rules": {"type": "object"}, "now": NOW, "replan": B}, ["student_id", "rules"]),
             lambda a: svc.set_rule_settings(a["student_id"], a["rules"], a.get("now"), a.get("replan", True)),
             mutates=True, tags=tag))
    add(Tool("recommendation.record_rule_waiver", "Record an SUGC waiver already granted by the institute "
             "{rule_id, reference, granted_by, date, course?, term?} on the student's academic record; only rules "
             "the manual marks waivable by SUGC are accepted. Replans with profile.changed.",
             obj({"student_id": SID, "waiver": {"type": "object"}, "now": NOW, "replan": B},
                 ["student_id", "waiver"]),
             lambda a: svc.record_rule_waiver(a["student_id"], a["waiver"], a.get("now"), a.get("replan", True)),
             mutates=True, tags=tag))


def _push_after_finish(reg: ToolRegistry, bridge: AssessmentRecommendationBridge) -> None:
    """finish_session also sends the session's evidence to the recommender (evidence.recorded, replan above
    MIN_ITEMS_FOR_REPLAN). Signals (theta, P(L), mastery) already moved on each submit_attempt and the planner
    reads P(L) live (D36); this push is what makes the plan react to a finished assessment without an agent having
    to remember the bridge call. A failed push never fails the finish: it is reported in ``evidence_push``."""
    tool = reg.tools.get("assessment.finish_session")
    if tool is None:
        return
    finish = tool.handler

    def handler(a: dict[str, Any]) -> Any:
        out = finish(a)
        try:
            res = bridge.push(a["student_id"], session_id=a["session_id"])
            push = {"ok": True, "replanned": res.get("replanned", False), "note": res.get("note", ""),
                    "evidence_ids": [e["evidence_id"] for e in res["payload"]["evidence"]]}
        except Exception as e:  # noqa: BLE001 - the session is closed either way; surface why the plan did not move
            push = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        if not isinstance(out, dict):
            return out
        out = {**out, "evidence_push": push}
        return out

    tool.handler = handler


def register_bridge(reg: ToolRegistry, bridge: AssessmentRecommendationBridge) -> None:
    _push_after_finish(reg, bridge)
    reg.add(Tool("bridge.assessment_to_recommendation", "Push tested evidence from the assessment agent into the "
                 "recommender (same skill ids and student record in both, D33): per-skill correct/total evidence "
                 "for each item's skills, and BKT P(L) as p_mastery for well-evidenced skills, then replans with "
                 "evidence.recorded. dry_run=true returns the payload without writing.",
                 obj({"assessment_student_id": SID, "recommendation_student_id": SID, "session_id": S,
                      "now": NOW, "dry_run": B, "min_attempts": I},
                     ["assessment_student_id"]),
                 lambda a: bridge.push(a["assessment_student_id"], a.get("recommendation_student_id"),
                                       a.get("session_id"), a.get("now"), bool(a.get("dry_run")),
                                       a.get("min_attempts", 3)),
                 mutates=True, tags=["bridge"]))


def register_plan_calendar_bridge(reg: ToolRegistry, bridge: PlanCalendarBridge) -> None:
    reg.add(Tool("bridge.plan_to_calendar", "Write the recommender's current (or a given version's) near-week study blocks (the plan's calendar_weeks) into "
                 "the Calendar Object as STUDY_BLOCKs via the Calendar Agent's SYNC_STUDY_PLAN: student-pinned "
                 "blocks are preserved, HARD conflicts are checked, older planner blocks in the window are "
                 "superseded. dry_run=true returns the calendar diff without writing.",
                 obj({"recommendation_student_id": SID, "calendar_student_id": SID, "version": I, "dry_run": B},
                     ["recommendation_student_id"]),
                 lambda a: bridge.push(a["recommendation_student_id"], a.get("calendar_student_id"),
                                       a.get("version"), bool(a.get("dry_run"))), mutates=True, tags=["bridge"]))
