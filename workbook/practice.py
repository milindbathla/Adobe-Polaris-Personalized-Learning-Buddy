"""Practice sets (D79): questions sampled from kb.source_question by course, answered in the app, saved in
student.practice_attempt. A practice set never counts towards mastery: it feeds behaviour tracking (attempts and a
study session of kind 'practice') and, through the gateway, an ordering signal for the recommender's quiz
suggestions.

Grading: a question whose answer is a clean number is checked by code ('auto'); every other question is
self-assessed against the stored answer or solution ('self'). The source (book, file, page, problem number) is never
shown to the student: practice is about the problem, not where it comes from.
"""
from __future__ import annotations

import hashlib
import math
import re
from datetime import timedelta
from typing import Any, Optional

import psycopg

from .service import ID, WorkbookError, WorkbookService, _now

NUMBER = re.compile(r"^\s*(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*([A-Za-z/%°^0-9 .·*-]{0,16})$")
# source markers some rows carry inline ("[Verified Source p.23]", "(BSL 2.B.10)"): stripped before display
SOURCE_MARK = re.compile(r"\[(?:verified\s+)?source[^\]]*\]|\((?:BSL|Fogler|Welty|Ogunnaike)[^)]*\)", re.I)
# questions that cannot be worked on their own: they point at a book's equations, figures or examples, ask for a
# download, give the answer away, run into the next textbook problem, or are far too long
UNUSABLE = re.compile(
    r"\b(?:eqns?\.|equations?\s*\(|(?:example|figure|fig\.|table|section|chapter)\s*\d)"
    r"|\bthis (?:book|chapter)\b|https?\s*:\s*//|\bsee below\b|\bsolution\s*:"
    r"|\[[^\]\n]*=[^\]\n]*\]\s*$|[?.]\s+\d{1,3}\s+\.\s+[A-Z]", re.I)
MAX_QUESTION_CHARS = 900


def _usable(text: Optional[str]) -> bool:
    t = _clean(text)
    return bool(t) and len(t) <= MAX_QUESTION_CHARS and not UNUSABLE.search(t)


RESULTS = ("correct", "partial", "wrong", "skipped")
SCORE = {"correct": 1.0, "partial": 0.5, "wrong": 0.0}


def _clean(text: Optional[str]) -> str:
    return SOURCE_MARK.sub("", text or "").strip()


def _number(text: Optional[str]) -> Optional[float]:
    m = NUMBER.match(text or "")
    if not m:
        return None
    try:
        v = float(m.group(1))
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def _auto_gradable(q: dict[str, Any]) -> bool:
    return q["question_type"] == "numeric" and q["answer_status"] == "given" and _number(q["answer"]) is not None


def _settings() -> dict[str, Any]:
    from recommendation_system.src.weekly_blocks import block_settings
    return block_settings()


class PracticeService:
    """Practice sets on top of the workbook's plumbing (one transaction + audit row per write, advisory lock)."""

    def __init__(self, wb: Optional[WorkbookService] = None):
        self.wb = wb or WorkbookService()

    # ------------------------------------------------------------------ start
    def start_practice(self, student_id: str, course_code: str, n: Optional[int] = None,
                       block_event_id: Optional[str] = None, actor: str = "student", idem_key: Optional[str] = None,
                       now: Optional[str] = None) -> dict[str, Any]:
        code = (course_code or "").strip().upper()
        if not re.fullmatch(r"[A-Z]{2,5}\d{3}[A-Z]?", code):
            raise WorkbookError("INVALID_ARGUMENTS", "course_code must be a course code such as CHE311")
        n = max(1, min(int(n or _settings()["practice_set_questions"]), 20))
        t = _now(now)
        set_id = f"ps_{hashlib.sha1(f'{student_id}:{code}:{t.isoformat()}:{idem_key}'.encode()).hexdigest()[:14]}"

        def fn(c: psycopg.Connection):
            # questions the student has not seen first, then the ones seen longest ago; a stable shuffle per set
            qs = c.execute(
                "SELECT q.question_id, q.question_type, q.answer_status, q.answer, q.question_text FROM kb.source_question q "
                "LEFT JOIN LATERAL (SELECT max(created_at) AS seen FROM student.practice_attempt a WHERE "
                "a.student_id = %s AND a.question_id = q.question_id AND a.invalid_at IS NULL) s ON true "
                "WHERE q.course_ref = %s AND q.invalid_at IS NULL AND coalesce(q.question_text, '') <> '' "
                "ORDER BY s.seen NULLS FIRST, md5(q.question_id || %s)",
                (student_id, code, set_id)).fetchall()
            # a course whose questions all fail the rule still gets a set, as before
            qs = ([q for q in qs if _usable(q["question_text"])] or qs)[:n]
            if not qs:
                raise WorkbookError("NOT_FOUND", f"no practice questions for {code} yet")
            for i, q in enumerate(qs, 1):
                c.execute("INSERT INTO student.practice_attempt (attempt_id, student_id, set_id, course_code, "
                          "question_id, seq, grading, block_event_id, created_at, origin) VALUES "
                          "(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                          (f"{set_id}-{i:02d}", student_id, set_id, code, q["question_id"], i,
                           "auto" if _auto_gradable(q) else "self", block_event_id, t, actor))
            return set_id, {"course_code": code, "questions": len(qs)}, {"set_id": set_id, "course_code": code,
                                                                         "questions": len(qs)}
        out = self.wb._write(student_id, actor, "practice.start", "practice_set", idem_key, fn)
        return {**self.get_practice(student_id, out["set_id"]), "audit_id": out.get("audit_id"),
                "duplicate": out.get("duplicate", False)}

    # ------------------------------------------------------------------ read
    def get_practice(self, student_id: str, set_id: str) -> dict[str, Any]:
        """The set as the student sees it: question text and type, never the source; the answer and solution only
        for questions already answered."""
        rows = self.wb._read(student_id, (
            "SELECT a.seq, a.question_id, a.grading, a.answer AS given, a.result, a.score, a.seconds, a.answered_at, "
            "a.course_code, a.created_at, q.question_text, q.question_type, q.options, q.answer, q.solution, "
            "q.difficulty FROM student.practice_attempt a JOIN kb.source_question q ON q.question_id = a.question_id "
            "WHERE a.student_id = %s AND a.set_id = %s AND a.invalid_at IS NULL ORDER BY a.seq"), (student_id, set_id))
        if not rows:
            raise WorkbookError("NOT_FOUND", "no such practice set")
        qs = []
        for r in rows:
            done = r["result"] is not None or (r["grading"] == "self" and r["given"])
            qs.append({
                "seq": r["seq"], "type": r["question_type"], "grading": r["grading"],
                "question": _clean(r["question_text"]), "options": [o for o in (r["options"] or [])
                                                                    if isinstance(o, (str, dict))],
                "difficulty": r["difficulty"], "your_answer": r["given"] or None, "result": r["result"],
                "answer": _clean(r["answer"]) or None if done else None,
                "solution": _clean(r["solution"]) or None if done else None,
                "needs_self_grade": r["grading"] == "self" and bool(r["given"]) and r["result"] is None})
        answered = [q for q in qs if q["result"] not in (None, "skipped")]
        return {"set_id": set_id, "course_code": rows[0]["course_code"], "started_at": rows[0]["created_at"],
                "questions": qs, "answered": len(answered), "total": len(qs),
                "counts_for_mastery": False}

    def list_practice(self, student_id: str, course_code: Optional[str] = None, limit: int = 30) -> dict[str, Any]:
        where, args = ["student_id = %s", "invalid_at IS NULL"], [student_id]
        if course_code:
            where.append("course_code = %s")
            args.append(course_code.upper())
        rows = self.wb._read(student_id, (
            f"SELECT set_id, course_code, min(created_at) AS started_at, max(answered_at) AS last_answer_at, "
            f"count(*) AS total, count(result) FILTER (WHERE result <> 'skipped') AS answered, count(result) AS done, "
            f"avg(score) FILTER (WHERE result IN ('correct', 'partial', 'wrong')) AS share_correct, "
            f"sum(coalesce(seconds, 0)) AS seconds FROM student.practice_attempt WHERE {' AND '.join(where)} "
            f"GROUP BY set_id, course_code ORDER BY min(created_at) DESC LIMIT %s"), [*args, max(1, min(limit, 200))])
        return {"sets": rows}

    # ------------------------------------------------------------------ answer
    def answer_practice(self, student_id: str, set_id: str, seq: int, answer: str = "",
                        result: Optional[str] = None, seconds: Optional[int] = None, actor: str = "student",
                        idem_key: Optional[str] = None, now: Optional[str] = None) -> dict[str, Any]:
        """Auto-graded: the answer is checked and the result returned with the stored answer. Self-assessed: the
        first call stores the answer and reveals the answer / solution; the student then sends ``result``
        (correct | partial | wrong). ``result='skipped'`` skips the question."""
        if result is not None and result not in RESULTS:
            raise WorkbookError("INVALID_ARGUMENTS", f"result must be one of {RESULTS}")
        if not ID.match(set_id or ""):
            raise WorkbookError("INVALID_ARGUMENTS", "bad set_id")
        answer = (answer or "")[:20000]
        t = _now(now)

        def fn(c: psycopg.Connection):
            a = c.execute("SELECT a.*, q.answer AS key FROM student.practice_attempt a JOIN kb.source_question q ON "
                          "q.question_id = a.question_id WHERE a.student_id = %s AND a.set_id = %s AND a.seq = %s AND "
                          "a.invalid_at IS NULL", (student_id, set_id, int(seq))).fetchone()
            if a is None:
                raise WorkbookError("NOT_FOUND", "no such question in this set")
            res, score = result, None
            if res is None and a["grading"] == "auto":
                key, got = _number(a["key"]), _number(answer)
                if got is None:
                    raise WorkbookError("INVALID_ARGUMENTS", "this question needs a number")
                tol = float(_settings().get("numeric_tolerance", 0.02))
                res = "correct" if abs(got - key) <= tol * max(abs(key), 1e-9) else "wrong"
            if res is not None:
                score = SCORE.get(res)
            # Resuming a finished set: a fresh answer to a question that finishing marked 'skipped' reopens it.
            reopen = res is None and bool(answer) and a["result"] == "skipped"
            c.execute("UPDATE student.practice_attempt SET answer = CASE WHEN %s <> '' THEN %s ELSE answer END, "
                      "result = CASE WHEN %s THEN NULL ELSE coalesce(%s, result) END, "
                      "score = CASE WHEN %s THEN NULL ELSE coalesce(%s, score) END, "
                      "seconds = coalesce(%s, seconds), answered_at = %s, version = version + 1 "
                      "WHERE attempt_id = %s",
                      (answer, answer, reopen, res, reopen, score, seconds, t, a["attempt_id"]))
            return a["attempt_id"], {"before": {"result": a["result"]}, "after": {"result": res}}, \
                {"set_id": set_id, "seq": int(seq), "result": res}
        self.wb._write(student_id, actor, "practice.answer", "practice_attempt", idem_key, fn)
        q = next(x for x in self.get_practice(student_id, set_id)["questions"] if x["seq"] == int(seq))
        return {**q, "set_id": set_id, "counts_for_mastery": False}

    # ------------------------------------------------------------------ finish
    def finish_practice(self, student_id: str, set_id: str, actor: str = "student", idem_key: Optional[str] = None,
                        now: Optional[str] = None) -> dict[str, Any]:
        """Close the set: unanswered questions become 'skipped', the time spent is logged as a study session of kind
        'practice', and the summary (with the ``struggled`` ordering signal) is returned."""
        t = _now(now)
        threshold = float(_settings().get("struggle_share", 0.5))

        def fn(c: psycopg.Connection):
            rows = c.execute("SELECT * FROM student.practice_attempt WHERE student_id = %s AND set_id = %s AND "
                             "invalid_at IS NULL ORDER BY seq", (student_id, set_id)).fetchall()
            if not rows:
                raise WorkbookError("NOT_FOUND", "no such practice set")
            c.execute("UPDATE student.practice_attempt SET result = 'skipped', version = version + 1 WHERE "
                      "set_id = %s AND student_id = %s AND result IS NULL AND invalid_at IS NULL",
                      (set_id, student_id))
            graded = [r for r in rows if r["result"] in SCORE]
            share = round(sum(SCORE[r["result"]] for r in graded) / len(graded), 3) if graded else None
            seconds = sum(r["seconds"] or 0 for r in rows)
            start = min(r["created_at"] for r in rows)
            minutes = round(max(seconds / 60, 1.0) if seconds else max((t - start).total_seconds() / 60, 1.0), 1)
            minutes = min(minutes, 600.0)
            sess = f"st_{set_id}"
            if c.execute("SELECT 1 FROM student.study_session WHERE session_id = %s", (sess,)).fetchone() is None:
                c.execute("INSERT INTO student.study_session (session_id, student_id, kind, started_at, ended_at, "
                          "minutes, course_code, note, source_ref, origin) VALUES (%s,%s,'practice',%s,%s,%s,%s,%s,%s,%s)",
                          (sess, student_id, start, start + timedelta(minutes=minutes), minutes, rows[0]["course_code"],
                           f"Practice set ({len(graded)}/{len(rows)} answered)", f"practice:{set_id}", actor))
            summary = {"set_id": set_id, "course_code": rows[0]["course_code"], "total": len(rows),
                       "answered": len(graded), "share_correct": share, "minutes": minutes,
                       "struggled": share is not None and len(graded) >= 2 and share < threshold,
                       "finished_at": t.isoformat(), "counts_for_mastery": False}
            return set_id, {"after": summary}, summary
        return self.wb._write(student_id, actor, "practice.finish", "practice_set", idem_key, fn)
