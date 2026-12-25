"""Grounding chunks for generation, validation and explanations, read from Postgres (decision D33).

Two kinds of chunk:

1. A course chunk per catalogue course (``kb.catalogue_course``, every department), source_type "course_topics".
   Course material is private, so a chunk holds only the syllabus topic list, credits, prerequisites and the
   reference books. Items must name one exact syllabus topic and are built on standard textbook knowledge of it;
   the validator checks the topic against the syllabus. Engine courses that the catalogue lacks get a chunk built
   from their engine topics. A course's skills come from the skill catalogue (catalog.py: engine topic links, then
   the central course -> skill map); a course with no mapped skill is still listed, and can be tested only under a
   skill the caller names.
2. A roadmap chunk per goal-workbook topic (``kb.workbook_topic``), source_type "roadmap": its title, scope,
   subtopics and what demonstrating it looks like. It grounds the topic's non-course skill (``nc_*``) and the sk_*
   skills the topic links to, so goals like UPSC or CAT are tested on their own syllabus, not a generic outline.

NPTEL lecture summaries are not used to write questions (user decision, D33). A skill with no chunk falls back to
a built-in outline made from the catalogue (its name and the topics that teach it), whose id starts with
"builtin:", so exports can flag items grounded only on that outline.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from . import catalog as CAT

# Doc: institute course notes, then course pages, then roadmap, then open resources.
SOURCE_PRIORITY = {"course_notes": 0, "course_page": 1, "course_topics": 1, "roadmap": 2, "open_resource": 3,
                   "builtin": 9}


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    skill_id: str
    title: str
    text: str
    course_code: str = ""
    module_id: str = ""
    provider: str = ""
    url: str = ""
    source_type: str = "open_resource"
    skill_ids: tuple[str, ...] = ()      # every skill this chunk can ground (course -> several skills)
    topics: tuple[str, ...] = ()         # syllabus topic list (course_topics and roadmap chunks)
    credits: str = ""
    prerequisite: str = ""
    references: str = ""
    origin: str = ""                     # table + key the chunk was read from

    @property
    def source_ref(self) -> str:
        return self.chunk_id

    def grounds(self, skill: str) -> bool:
        return skill == self.skill_id or skill in self.skill_ids


def _tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", s.lower()) if len(t) > 2}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


@dataclass
class KnowledgeBase:
    chunks: list[Chunk]
    by_id: dict[str, Chunk] = field(init=False)
    report: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.by_id = {c.chunk_id: c for c in self.chunks}
        self._courses = {c.course_code: c for c in self.chunks if c.course_code}
        self._by_skill: dict[str, list[Chunk]] = {}
        for c in self.chunks:
            for s in dict.fromkeys((c.skill_id, *c.skill_ids)):
                if s:
                    self._by_skill.setdefault(s, []).append(c)

    def by_course(self, course_code: str) -> Chunk | None:
        return self._courses.get(course_code)

    def courses_titled(self, name: str, limit: int = 6) -> list[str]:
        """Catalogue courses whose title carries every content word of ``name`` ("Operating Systems" -> CS330,
        "Databases" -> CS315), shortest title first: where a skill without a course link is actually taught."""
        def toks(s: str) -> set[str]:
            out = set()
            for w in re.findall(r"[a-z]+", (s or "").lower()):
                if len(w) > 2 and w not in ("and", "the", "for", "with", "introduction", "fundamentals"):
                    out.add(w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w)
            return out
        want = toks(name)
        if not want:
            return []
        hits = [(len(c.title), code) for code, c in self._courses.items() if want <= toks(c.title)]
        return [code for _, code in sorted(hits)[:limit]]

    def retrieve(self, skill: str, query: str = "", k: int = 4, course_code: str | None = None) -> list[Chunk]:
        """Course pinned by the blueprint wins; else lexical retrieval within the skill by source priority."""
        if course_code:
            c = self.by_course(course_code)
            if c is not None:
                return [c]
        q = _tokens(query)
        pool = list(self._by_skill.get(skill, []))
        if not pool:
            return [self.outline(skill)]
        pool.sort(key=lambda c: (SOURCE_PRIORITY.get(c.source_type, 5), -len(q & _tokens(c.title + " " + c.text))))
        return pool[:k]

    def outline(self, skill: str) -> Chunk:
        """The built-in outline for a skill with no chunk: its catalogue name and the topics that teach it."""
        cid = f"builtin:skill_outline:{skill}"
        if cid in self.by_id:
            return self.by_id[cid]
        cat = CAT.get() if CAT.installed() else None
        name = cat.name(skill) if cat else skill
        topics = sorted(t for t, ss in (cat.topic_skills.items() if cat else ()) if skill in ss)[:12]
        c = Chunk(cid, skill, f"Outline: {name}", f"{name}." + (f" Topics that teach it: {', '.join(topics)}."
                                                                 if topics else ""),
                  provider="builtin", source_type="builtin")
        self.by_id[cid] = c
        return c

    @staticmethod
    def is_builtin(source_ref: str) -> bool:
        return source_ref.startswith("builtin:")

    @staticmethod
    def match_topic(topic: str, chunk: Chunk) -> str | None:
        """Deterministic syllabus check: returns the syllabus topic the item's topic matches, or None."""
        t = _norm(topic)
        if not t:
            return None
        for st in chunk.topics:
            n = _norm(st)
            if t == n or (len(t) >= 6 and (t in n or n in t)):
                return st
        tt = _tokens(topic)
        best, score = None, 0.0
        for st in chunk.topics:
            s = _tokens(st)
            if s and tt:
                j = len(tt & s) / len(tt | s)
                if j > score:
                    best, score = st, j
        return best if score >= 0.5 else None


# ---------------------------------------------------------------------------------------------- loading
def _credits(raw: Any) -> str:
    if isinstance(raw, dict) and raw.get("raw"):
        return str(raw["raw"])
    return ""


def _split(text: str) -> list[str]:
    return [p.strip(" .") for p in re.split(r"[;\n]", text or "") if len(p.strip(" .")) >= 3]


def load_chunks(c: Any, cat: CAT.Catalog, engine_kb: Optional[Any] = None) -> tuple[list[Chunk], dict[str, Any]]:
    """Chunks from an open psycopg connection (dict rows). ``engine_kb``: the engine KnowledgeBase, for engine
    courses the catalogue lacks."""
    chunks: list[Chunk] = []
    rep = {"courses": 0, "courses_without_skill": 0, "courses_without_syllabus": 0, "workbook_topics": 0}
    prereq: dict[str, list[str]] = {}
    for r in c.execute("SELECT course_code, expression, prereq_code FROM kb.catalogue_prereq WHERE invalid_at IS NULL "
                       "ORDER BY course_code, ord"):
        prereq.setdefault(r["course_code"], []).append(r["expression"] or r["prereq_code"])
    seen: set[str] = set()
    for r in c.execute("SELECT code, title, dept, credits, content, topics, textbooks FROM kb.catalogue_course "
                       "WHERE invalid_at IS NULL ORDER BY code"):
        topics = [str(t).strip() for t in (r["topics"] or []) if str(t).strip()]
        if not topics:
            rep["courses_without_syllabus"] += 1  # a stub (title only): nothing to build a question on
            continue
        skills = tuple(cat.skills_for_course(r["code"]))
        rep["courses_without_skill"] += not skills
        title = (r["title"] or "").strip().rstrip(".")
        chunks.append(Chunk(
            chunk_id=f"course:{r['code']}", skill_id=skills[0] if skills else "", skill_ids=skills, title=title,
            text=f"{r['code']} {title}. Syllabus topics: " + "; ".join(topics), course_code=r["code"],
            provider="course catalogue (topics only)", source_type="course_topics", topics=tuple(topics),
            credits=_credits(r["credits"]), prerequisite="; ".join(dict.fromkeys(prereq.get(r["code"], []))),
            references=(r["textbooks"] or "").strip(), origin=f"kb.catalogue_course#{r['code']}"))
        seen.add(r["code"])
        rep["courses"] += 1
    if engine_kb is not None:  # engine courses with no catalogue syllabus: their engine topics are the syllabus
        by_course: dict[str, list[str]] = {}
        for t in engine_kb.competency.topics:
            if t.course_code:
                by_course.setdefault(t.course_code, []).append(t.title)
        for course in engine_kb.structure.courses:
            if course.code in seen or not by_course.get(course.code):
                continue
            skills = tuple(cat.skills_for_course(course.code))
            topics = by_course[course.code]
            chunks.append(Chunk(
                chunk_id=f"course:{course.code}", skill_id=skills[0] if skills else "", skill_ids=skills,
                title=course.title, text=f"{course.code} {course.title}. Syllabus topics: " + "; ".join(topics),
                course_code=course.code, provider="engine KB (topics only)", source_type="course_topics",
                topics=tuple(topics), credits=str(course.credits), origin=f"kb.course#{course.code}"))
            rep["courses"] += 1
    for r in c.execute(
            "SELECT t.id, t.goal_id, t.title, t.scope, t.subtopics, t.demonstration, m.noncourse_skill_id, "
            "       m.course_links "
            "  FROM kb.workbook_topic t LEFT JOIN kb.topic_skill_mapping m ON m.topic_id = t.id AND m.invalid_at IS NULL "
            " WHERE t.invalid_at IS NULL ORDER BY t.id"):
        skills = tuple(dict.fromkeys(s for s in [r["noncourse_skill_id"], *[x.get("skill_id") for x in
                                                                            (r["course_links"] or [])]]
                                     if cat.has(s)))
        if not skills:
            continue
        sub = _split(r["subtopics"] or "")
        text = f"{r['title']}. Scope: {r['scope'] or '-'}. Subtopics: {'; '.join(sub) or '-'}. " \
               f"Demonstrate by: {r['demonstration'] or '-'}"
        chunks.append(Chunk(
            chunk_id=f"workbook:{r['id']}", skill_id=skills[0], skill_ids=skills, title=r["title"], text=text,
            module_id=r["id"], provider="goal workbook", source_type="roadmap", topics=tuple([r["title"], *sub]),
            origin=f"kb.workbook_topic#{r['id']}"))
        rep["workbook_topics"] += 1
    return chunks, rep
