"""The student workbook (workbook/service.py) as gateway tools: notes and folders, flashcards, study sessions and
assignments / quizzes. Every write takes ``actor`` (student | agent | admin) and an optional ``idem_key``; the web
app sends actor=student, an agent sends actor=agent (so a quiz the agent adds shows as added by the buddy)."""
from __future__ import annotations

from typing import Any

from workbook.service import QUIZ_FORMATS, WorkbookService

from .registry import Tool, ToolRegistry, obj

S = {"type": "string"}
I = {"type": "integer"}
N = {"type": "number"}
B = {"type": "boolean"}
SID = {"type": "string", "description": "student id"}
ACTOR = {"type": "string", "enum": ["student", "agent", "admin"], "description": "who is writing (default student)"}
IDEM = {"type": "string", "description": "idempotency key: a retry with the same key returns the first result"}
NOW = {"type": "string", "description": "ISO-8601 'now' (default: the server clock)"}
W = {"actor": ACTOR, "idem_key": IDEM, "now": NOW}


def register_workbook(reg: ToolRegistry, svc: WorkbookService) -> None:
    tag = ["workbook"]

    def add(name: str, desc: str, props: dict[str, Any], required: list[str], fn, mutates: bool = False,
            slow: bool = False) -> None:
        reg.add(Tool(name, desc, obj({"student_id": SID, **props, **(W if mutates else {})}, ["student_id", *required]),
                     lambda a: fn(**a), mutates=mutates, slow=slow, tags=tag))

    # notes
    add("workbook.list_folders", "The student's note folders with their note counts.", {}, [], svc.list_folders)
    add("workbook.save_folder", "Create a note folder, or change one (send folder_id): name, colour, whether it is for "
        "a course or a skill, and its course code.",
        {"name": S, "folder_id": S, "color": S, "kind": {"type": "string", "enum": ["course", "skill"]},
         "course_code": S}, ["name"], svc.save_folder, True)
    add("workbook.reorder_folders", "Put the student's note folders in the order given.",
        {"folder_ids": {"type": "array", "items": S}}, ["folder_ids"], svc.reorder_folders, True)
    add("workbook.delete_folder", "Remove a folder; its notes stay, outside any folder.", {"folder_id": S},
        ["folder_id"], svc.delete_folder, True)
    add("workbook.list_notes", "The student's notes (newest first), optionally in one folder, for one course or "
        "matching a search.", {"folder_id": S, "query": S, "course_code": S, "limit": I}, [], svc.list_notes)
    add("workbook.get_note", "One note in full, with the flashcard decks made from it.", {"note_id": S},
        ["note_id"], svc.get_note)
    add("workbook.get_note_original", "The PDF a note was made from (base64), if it came from an upload.", {"note_id": S},
        ["note_id"], svc.get_note_original)
    add("workbook.save_note", "Create or edit a note (send note_id and expected_version to edit).",
        {"title": S, "body": S, "note_id": S, "folder_id": S, "course_code": S,
         "tags": {"type": "array", "items": S}, "expected_version": I}, ["title"], svc.save_note, True)
    add("workbook.move_notes", "Put notes into a folder.", {"note_ids": {"type": "array", "items": S}, "folder_id": S},
        ["note_ids", "folder_id"], svc.move_notes, True)
    add("workbook.delete_note", "Remove a note (kept in history).", {"note_id": S}, ["note_id"], svc.delete_note, True)
    add("workbook.upload_file", "Store a photo, video, PDF or Word file (base64) as a note of its own. No model reads it yet.",
        {"filename": S, "content_b64": S, "title": S, "folder_id": S, "course_code": S}, ["filename", "content_b64"],
        svc.upload_file, True, slow=True)
    add("workbook.summarise_notes", "Summarise up to 10 of the student's notes with the LLM (the notes are sent as data). "
        "Nothing is stored.", {"note_ids": {"type": "array", "items": S}}, ["note_ids"],
        lambda student_id, note_ids: svc.summarise_notes(student_id, note_ids), slow=True)
    add("workbook.create_note_quiz", "Write a multiple-choice practice quiz from up to 30 of the student's notes with "
        "the LLM and keep it in their Quizzes. It does not change mastery.",
        {"note_ids": {"type": "array", "items": S}, "title": S, "course_code": S}, ["note_ids", "title"],
        svc.create_note_quiz, True, slow=True)
    add("workbook.get_note_quiz", "A notes quiz: its questions without answers, and past attempts.",
        {"assignment_id": S}, ["assignment_id"], svc.get_note_quiz)
    add("workbook.answer_note_quiz", "Grade one attempt at a notes quiz; answers maps question index to option index.",
        {"assignment_id": S, "answers": {"type": "object"}, "seconds": N}, ["assignment_id", "answers"],
        svc.answer_note_quiz, True)
    # short-term goals (near-term, ticked off; career goals are the planner's)
    add("workbook.list_short_goals", "The student's own short-term goals (e.g. 'finish Optics by Friday'), open first.",
        {"include_done": B}, [], svc.list_short_goals)
    add("workbook.save_short_goal", "Add or rename a short-term goal, with an optional due date and course. Not a career "
        "goal: those are recommendation.switch_goal.", {"title": S, "goal_id": S, "due_at": S, "course_code": S},
        ["title"], svc.save_short_goal, True)
    add("workbook.set_short_goal_status", "Mark a short-term goal done, dropped, or open again.",
        {"goal_id": S, "status": {"type": "string", "enum": ["open", "done", "dropped"]}}, ["goal_id", "status"],
        svc.set_short_goal_status, True)
    # product metrics events (web app -> student.metric_event; read by the DB viewer's Metrics page)
    reg.add(Tool("workbook.record_metric", "Record one product metrics event: exposure or app_open (ref = browser session), "
                 "rating (value 1-5, ref = quiz), nps (value 0-10), mastery (skill, before, after 0-100), explain_correct "
                 "(understood, corrected). A plain log, so no actor or idempotency key.",
                 obj({"student_id": SID, "kind": {"type": "string", "enum": list(WorkbookService.METRIC_KINDS)}, "value": I,
                      "ref": S, "skill": S, "before": N, "after": N, "understood": B, "corrected": B, "now": NOW},
                     ["student_id", "kind"]),
                 lambda a: svc.record_metric(**a), mutates=True, tags=tag))
    # PDFs -> notes
    add("workbook.list_documents", "PDFs the student uploaded, with how each was read and the note made from it.", {}, [],
        svc.list_documents)
    add("workbook.upload_pdf", "Store a PDF (base64) and turn it into a note: pages with a text layer are read locally, "
        "scanned pages by the OCR model through OpenRouter. Flashcards are then made from the note.",
        {"filename": S, "content_b64": S, "folder_id": S, "course_code": S}, ["filename", "content_b64"],
        svc.upload_pdf, True, slow=True)
    # flashcards
    add("workbook.list_decks", "Flashcard decks with card counts and how many are due.", {}, [], svc.list_decks)
    add("workbook.list_cards", "Flashcards, optionally of one deck or only those due for review.",
        {"deck_id": S, "due_only": B, "limit": I, "now": NOW}, [], svc.list_cards)
    add("workbook.add_card", "Add a flashcard by hand: to a deck, to a note's deck (note_id), or to 'My cards'.",
        {"question": S, "answer": S, "deck_id": S, "note_id": S, "card_id": S}, ["question", "answer"],
        svc.add_card, True)
    add("workbook.delete_card", "Remove one flashcard.", {"deck_id": S, "card_id": S}, ["deck_id", "card_id"],
        svc.delete_card, True)
    add("workbook.review_card", "Record a review: grade 0-5 (below 3 = forgot). The next due date is computed (SM-2).",
        {"deck_id": S, "card_id": S, "grade": I}, ["deck_id", "card_id", "grade"], svc.review_card, True)
    add("workbook.generate_cards", "Make flashcards from a note with the LLM (the note is sent as data). The cards "
        "can be edited or deleted afterwards.", {"note_id": S}, ["note_id"], svc.generate_cards_from_note, True,
        slow=True)
    # study tracking
    add("workbook.start_study", "Start the study timer (one runs at a time; a running one is returned as is).",
        {"course_code": S, "skill_id": S, "topic": S, "session_id": S}, [], svc.start_study, True)
    add("workbook.stop_study", "Stop the running study timer and save the minutes.", {"session_id": S, "note": S},
        [], svc.stop_study, True)
    add("workbook.log_study", "Log a study session after the fact (kind manual), or a calendar study block done "
        "(kind calendar, source_ref = its event id; counted once).",
        {"started_at": S, "minutes": N, "course_code": S, "skill_id": S, "topic": S, "note": S,
         "kind": {"type": "string", "enum": ["manual", "calendar"]}, "source_ref": S, "session_id": S},
        ["started_at", "minutes"], svc.log_study, True)
    add("workbook.delete_study", "Remove a logged study session.", {"session_id": S}, ["session_id"],
        svc.delete_study, True)
    add("workbook.list_study", "Study sessions (newest first) and the running timer, if any.",
        {"since": S, "until": S, "limit": I}, [], svc.list_study)
    add("workbook.study_summary", "Study minutes for week | month | year | overall, by day / month / term, by course, "
        "and the streak.", {"period": {"type": "string", "enum": ["week", "month", "year", "overall"]}, "now": NOW},
        [], svc.study_summary)
    # assignments and quizzes
    add("workbook.list_assignments", "Assignments and quizzes (agent- or student-added), newest due first.",
        {"kind": {"type": "string", "enum": ["assignment", "quiz", "project"]}, "status": S, "limit": I}, [],
        svc.list_assignments)
    add("workbook.assignment_history", "Every earlier version and the audit trail of one assignment or quiz.",
        {"assignment_id": S}, ["assignment_id"], svc.history)
    add("workbook.save_assignment", "Add or edit an assignment, or add a quiz to the student's Quizzes tab "
        "(kind=quiz, with course_code or skill_id, quiz_format and an optional due date). Use actor=agent when the "
        "Polaris adds it.",
        {"title": S, "kind": {"type": "string", "enum": ["assignment", "quiz"]}, "assignment_id": S, "course_code": S,
         "skill_id": S, "due_at": S, "description": S, "quiz_format": {"type": "string", "enum": list(QUIZ_FORMATS)},
         "deliverables": {"type": "array", "items": {"type": "object"}}, "expected_version": I,
         "topic": {"type": "string", "description": "quiz: the exact syllabus topic of course_code (assessment.search_topics)"}}, ["title"],
        svc.save_assignment, True)
    add("workbook.update_assignment_status", "Move an assignment or quiz to todo | in_progress | submitted | graded | "
        "cancelled, with its score (0-1) and quiz session once started.",
        {"assignment_id": S, "status": S, "score": N, "quiz_session_id": S}, ["assignment_id", "status"],
        svc.update_assignment_status, True)
    add("workbook.delete_assignment", "Remove an assignment or quiz (kept in history).", {"assignment_id": S},
        ["assignment_id"], svc.delete_assignment, True)


def register_practice(reg: ToolRegistry, wb: WorkbookService, recommendation: Any) -> None:
    """Practice sets and the monthly capstone (D79). A finished practice set sends its outcome to the recommender as
    an ordering signal only (recommendation.record_practice_signal): never mastery evidence, no replan."""
    from workbook.capstone import CapstoneService
    from workbook.practice import PracticeService

    ps, cs = PracticeService(wb), CapstoneService(wb)
    tag = ["workbook"]

    def add(name: str, desc: str, props: dict[str, Any], required: list[str], fn, mutates: bool = False,
            slow: bool = False) -> None:
        reg.add(Tool(name, desc, obj({"student_id": SID, **props, **(W if mutates else {})}, ["student_id", *required]),
                     lambda a: fn(**a), mutates=mutates, slow=slow, tags=tag))

    def finish(student_id: str, set_id: str, **kw: Any) -> dict[str, Any]:
        out = ps.finish_practice(student_id, set_id, **kw)
        try:
            sig = recommendation.record_practice_signal(student_id, out["course_code"], out.get("share_correct"),
                                                        out.get("answered", 0), out.get("struggled", False),
                                                        out.get("finished_at"))
        except Exception as e:  # noqa: BLE001  the set is saved either way; the signal is only an ordering hint
            sig = {"recorded": False, "note": f"practice signal not recorded: {type(e).__name__}"}
        return {**out, "practice_signal": sig}

    def ensure_capstone(student_id: str, now: Any = None, **_: Any) -> dict[str, Any]:
        return cs.ensure(student_id, recommendation.capstone_context(student_id), now=now)

    add("workbook.start_practice", "Open a practice set for a course: questions sampled from the course's question "
        "bank (unseen first). Practice never counts towards mastery.",
        {"course_code": S, "n": I, "block_event_id": S}, ["course_code"], ps.start_practice, True)
    add("workbook.get_practice", "One practice set as the student sees it (answers only for answered questions).",
        {"set_id": S}, ["set_id"], ps.get_practice)
    add("workbook.list_practice", "The student's practice sets, newest first, with how much was answered and how well.",
        {"course_code": S, "limit": I}, [], ps.list_practice)
    add("workbook.answer_practice", "Answer one question of a practice set. A numeric question is checked; any other "
        "is self-assessed: the first call reveals the answer, then send result=correct|partial|wrong.",
        {"set_id": S, "seq": I, "answer": S, "result": {"type": "string", "enum": ["correct", "partial", "wrong",
                                                                                    "skipped"]}, "seconds": I},
        ["set_id", "seq"], ps.answer_practice, True)
    add("workbook.finish_practice", "Close a practice set: logs the time as practice and sends the outcome to the "
        "planner as an ordering signal (not mastery).", {"set_id": S}, ["set_id"], finish, True)
    add("workbook.ensure_capstone", "The running monthly capstone project; closes last month's and writes a new one "
        "(LLM) when none is running.", {}, [], ensure_capstone, True, slow=True)
    add("workbook.checkin_capstone", "The student's check-in on the running capstone: a note and progress 0-100.",
        {"assignment_id": S, "note": S, "progress": I}, ["assignment_id", "note"], cs.checkin, True)
