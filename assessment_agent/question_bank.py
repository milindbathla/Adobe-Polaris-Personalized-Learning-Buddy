"""The department question bank (kb.source_question, D34): the questions every generated question is built from.

The bank holds real questions written for the institute's courses: a topic, the question, its answer, sometimes a
solution, the question type. The writer (writer.py) gets up to ``bank_exemplars`` of them, all on the slot's topic,
chosen by course, then topic words. Each question it writes is a variant of one of them. A topic with no bank
question gets no question.

Bank questions are untrusted ingested text: they go inside the prompt's <data> block (CLAUDE.md section 2).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset("the of and a an to in for on with by is are be as at or from that this which what how".split())


def _stem(w: str) -> str:
    # a light plural strip, so "reactors" meets "reactor" and "trees" meets "tree"
    return w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w


def _tokens(s: str) -> set[str]:
    return {_stem(w) for w in _WORD.findall((s or "").lower()) if len(w) > 2 and w not in _STOP}


def _base(code: str) -> str:
    # catalogue spellings carry a suffix (CS330A); course chunks may not
    return code[:-1] if code and code[-1].isalpha() and code[-2:-1].isdigit() else (code or "")


_DEPT_ALIAS = {"MSO": "MTH", "ESO": "ES", "ESC": "ES", "BSE": "BSBE", "CHM": "CHM"}


def _dept(code: str) -> str:
    m = re.match(r"[A-Z]+", code or "")
    p = m.group(0) if m else ""
    return _DEPT_ALIAS.get(p, p)


@dataclass(frozen=True)
class BankQuestion:
    question_id: str
    course: str
    dept: str
    topic: str
    subtopic: str
    text: str
    qtype: str
    answer: str
    solution: str

    def view(self) -> dict[str, Any]:
        """What the writer and the checker see: the whole question, answer and solution, so both work from the
        bank's own working rather than from what the model remembers."""
        return {"bank_id": self.question_id, "topic": self.topic, "question_type": self.qtype,
                "question": self.text, "answer": self.answer, "solution": self.solution}


class QuestionBank:
    def __init__(self, questions: list[BankQuestion]):
        self.questions = questions
        self.by_course: dict[str, list[BankQuestion]] = {}
        for q in questions:
            self.by_course.setdefault(_base(q.course), []).append(q)
        self._tok = {q.question_id: _tokens(f"{q.topic} {q.subtopic} {q.text}") for q in questions}
        self._ttok = {q.question_id: _tokens(f"{q.topic} {q.subtopic}") for q in questions}  # the topic fields
        # rare words decide relevance ("linked", "replacement"); common ones ("data", "group") match across fields
        df: dict[str, int] = {}
        for ts in self._tok.values():
            for w in ts:
                df[w] = df.get(w, 0) + 1
        n = max(1, len(questions))
        self._idf = {w: math.log(n / d) for w, d in df.items()}

    @classmethod
    def from_db(cls, c: Any) -> "QuestionBank":
        """Every live question with text and an answer. An absent table (no D34 ingest) is an empty bank."""
        if c.execute("SELECT to_regclass('kb.source_question') IS NOT NULL AS ok").fetchone()["ok"] is not True:
            return cls([])
        rows = c.execute(
            "SELECT question_id, course_ref, dept, topic, subtopic, question_text, question_type, answer, solution "
            "FROM kb.source_question WHERE invalid_at IS NULL AND question_text <> '' "
            "AND coalesce(answer, '') <> '' ORDER BY ord, question_id").fetchall()
        return cls([BankQuestion(str(r["question_id"]), r["course_ref"] or "", r["dept"] or "", r["topic"] or "",
                                 r["subtopic"] or "", r["question_text"] or "", (r["question_type"] or "").lower(),
                                 r["answer"] or "", r["solution"] or "") for r in rows])

    def exemplars(self, *, courses: list[str], topic: str, skill_name: str, k: int = 3,
                  coverage: float = 0.5) -> list[BankQuestion]:
        """Up to ``k`` questions for a blueprint cell. Candidates: the cell's courses first, else every question;
        ranked by topic and skill-word overlap. Deterministic (ties by id)."""
        pool: list[BankQuestion] = []
        for c in courses:
            pool += self.by_course.get(_base(c), [])
        want = _tokens(f"{topic} {skill_name}")
        want_topic = _tokens(topic) or want
        if not want_topic:
            return []
        own_course = bool(pool)
        if not pool:
            # none of the cell's courses has bank questions: stay inside their departments (CS -> CS*, MSO -> MTH);
            # only a cell with no course at all searches the whole bank
            prefixes = {_dept(c) for c in courses if _dept(c)}
            pool = [q for q in self.questions if _dept(q.course) in prefixes] if prefixes else self.questions

        def rel(q: BankQuestion) -> float:
            # the cell's topic words in the question's own topic fields count double: "group" in a question's text
            # is weak evidence, "page replacement" in its topic is strong
            on_topic = sum(self._idf.get(w, 0.0) for w in want_topic & self._ttok[q.question_id])
            return 2 * on_topic + sum(self._idf.get(w, 0.0) for w in want & self._tok[q.question_id])

        # the topic's rare-word weight; a word the bank never uses ("sql" when no databases course is ingested)
        # counts at the bank's highest weight, so a topic the bank cannot cover finds no off-course exemplar
        top = max(self._idf.values(), default=1.0)
        mass = sum(self._idf.get(w, top) for w in want_topic) or 1.0

        def topical(q: BankQuestion) -> bool:
            # topic words in the question's topic fields count fully, in its text by half
            if not want_topic & self._ttok[q.question_id]:
                return False  # the question must be about the topic, not merely use one of its words
            hit = sum(self._idf.get(w, 0.0) * (1.0 if w in self._ttok[q.question_id] else 0.5)
                      for w in want_topic & self._tok[q.question_id])
            return hit >= coverage * mass

        def key(q: BankQuestion) -> tuple:
            return (-int(rel(q) // 5), q.question_id)

        # every exemplar is on the topic: from the cell's own course a question whose topic fields share a topic
        # word; from elsewhere only one that covers at least ``coverage`` of the topic's rare-word weight, so a
        # linked-list cell never gets a biology exemplar
        ranked = [q for q in sorted(pool, key=key)
                  if (own_course and want_topic & self._ttok[q.question_id]) or (not own_course and topical(q))]
        return self._rerank(ranked, f"{topic} {skill_name}".strip(), rel)[:k]

    @staticmethod
    def _rerank(ranked: list[BankQuestion], query: str, rel: Any) -> list[BankQuestion]:
        """Hybrid re-rank (D84) of the pool that already passed the word gates: closeness in meaning to the cell's
        topic joins the word relevance, so a paraphrased exemplar can lead. It never adds a question the gates
        dropped (a question that only shares a word must not become an exemplar). No hybrid: the order is kept."""
        try:
            from orchestrator.retrieval import hybrid as _hy
            h = _hy.current()
        except Exception:  # noqa: BLE001
            return ranked
        if h is None or h.bank is None or len(ranked) < 2 or not query:
            return ranked
        head = ranked[:200]
        try:
            qv = h.qvec(query)
            vecs = h.bank.questions([q.question_id for q in head]) if qv is not None else {}
        except Exception:  # noqa: BLE001
            return ranked
        if not vecs:
            return ranked
        cos = _hy.cosines(qv, vecs)
        top = max((rel(q) for q in head), default=0.0) or 1.0
        w = float(_hy.cfg("rerank_weight"))

        def key(q: BankQuestion) -> tuple:
            mix = rel(q) / top + w * max(0.0, cos.get(q.question_id, 0.0))
            return (-int(mix * 4), q.question_id)

        return sorted(head, key=key) + ranked[200:]
