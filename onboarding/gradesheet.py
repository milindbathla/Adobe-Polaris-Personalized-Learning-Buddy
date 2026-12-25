"""Gradesheet parsing: redacted lines -> course ledger. Deterministic, no model (skill file section 7).

Rules:
- A missing or unreadable grade is ``None``, never a failure. A course not on the sheet is not presumed passed.
- Codes are checked against the catalogue; an unknown code is kept and listed as a pending reference.
- Terms are normalised to the engines' labels (recommendation_system/src/terms.py): calendar year plus half, so
  ``2024-EVEN`` is Jan-May 2024 and comes before ``2024-ODD`` (Jul-Dec 2024). The second semester of academic year
  2023-24 is therefore ``2024-EVEN``. The engines have no summer term: a summer course is recorded with the even
  semester just before it, with a warning, as is any wording that made us assume.
"""
from __future__ import annotations

import re
from typing import Any, Optional

import psycopg

from recommendation_system.src.graph import resolve_code

from .models import CourseRow, GradesheetExtraction

CODE = re.compile(r"\b([A-Z]{2,4})\s?(\d{3}[A-Z]?)\b")
ENGINE_TERM = re.compile(r"\b(20\d\d)-(ODD|EVEN|SUMMER)\b", re.I)
AY_TERM = re.compile(r"\b(20\d\d)\s*[-/]\s*(?:20)?\d{2}\b[\s,/:-]*(?:sem(?:ester)?\s*)?(I{1,2}|[12]|odd|even|summer)\b",
                     re.I)
SEASON_TERM = re.compile(r"\b(odd|even|autumn|fall|spring|winter|summer)\s*(?:sem(?:ester)?|term)?\s*[,:-]?\s*(20\d\d)\b",
                         re.I)
SEM_N = re.compile(r"\bsem(?:ester)?\s*[-:]?\s*(\d{1,2})\b", re.I)
SEM_HEAD = re.compile(r"^\s*[•\-*]?\s*sem(?:ester)?\s*[-:]?\s*(\d{1,2})\b", re.I)
SUMMER_TERM_N = re.compile(r"^\s*[•\-*]?\s*Summer\s+(?:term|sem(?:ester)?)\s*[-:]?\s*(\d{1,2})\b", re.I)
YEAR_N = re.compile(r"\byear\s*[-:]?\s*(\d{1,2})\b", re.I)
CPI = re.compile(r"\b(?:CPI|CGPA)\b\s*(?:is\b)?[\s:=-]*(\d{1,2}(?:\.\d{1,3})?)", re.I)
EARNED_CR = re.compile(r"\b(\d{1,3}(?:\.\d{1,2})?)\s+credits?\s+earned\b", re.I)
SPI = re.compile(r"\b(?:SPI|SGPA|Term\s+GPA)\b\s*[:=]?\s*(\d{1,2}(?:\.\d{1,3})?)", re.I)
PROGRAMME = re.compile(r"\b(B\.?\s?Tech|B\.?\s?S\b|M\.?\s?Sc|Dual\s+Degree|M\.?\s?Tech|BS-MS)\b[^\n·|]{0,70}", re.I)
_PROG_TAIL = re.compile(r"\s*(?:·|\||\(|\b(?:year|sem(?:ester)?)\b).*$", re.I)
NUMBER = re.compile(r"(?<![\w.])(\d{1,2}(?:\.\d)?)(?![\w.])")
_NON_COURSE_SECTION = re.compile(
    r"^\s*(?:Diagnostic\s+skills|Constraints|Goal|Interests\s+and\s+extracurricular|Learning\s+preference)\b", re.I)
_CURRENT_LIST = re.compile(r"^\s*[•\-*]?\s*Current\s+courses\b", re.I)
# a numbered table row ("7 2025-26 1 CODE title ...") and the "type grade credits" that closes it
_TABLE_ROW = re.compile(r"^\s*\d{1,3}\s+20\d\d-\d\d\s+\S+\s+[A-Z]{2,4}\s?\d{3}[A-Z]?\b")
_ROW_END = re.compile(r"\b[A-Z]{2,4}\s+(?:A\*|[A-F]\+?|S|X)\s+\d{1,2}(?:\s+NA)?\s*$")
_CPI_SPI = re.compile(r"\bCPI\s*/\s*SPI\b\D*(\d{1,2}(?:\.\d{1,3})?)\s*/\s*(\d{1,2}(?:\.\d{1,3})?)", re.I)
_COURSE_GRADE_PAIR = re.compile(r"\b([A-Z]{2,4})\s?(\d{3}[A-Z]?)\s*\(([^)]+)\)")


def _term_from(line: str, warnings: list[str]) -> Optional[str]:
    m = ENGINE_TERM.search(line)
    if m:
        return f"{m.group(1)}-{m.group(2).upper()}"
    m = AY_TERM.search(line)
    if m:  # academic year Y-(Y+1): semester I is Jul-Dec Y, semester II is Jan-May Y+1
        y, s = int(m.group(1)), m.group(2).lower()
        if s in ("i", "1", "odd"):
            return f"{y}-ODD"
        if s == "summer":
            warnings.append(f"'{m.group(0)}': the engines have no summer term; recorded as {y + 1}-EVEN")
        return f"{y + 1}-EVEN"
    m = SEASON_TERM.search(line)
    if m:  # a season with a calendar year
        s, y = m.group(1).lower(), int(m.group(2))
        if s in ("odd", "autumn", "fall"):
            return f"{y}-ODD"
        if s == "summer":
            warnings.append(f"'{m.group(0)}': the engines have no summer term; recorded as {y}-EVEN")
        elif s == "winter":
            warnings.append(f"'{m.group(0)}' read as the Jan-May semester of {y}")
        return f"{y}-EVEN"
    m = SEM_N.search(line)
    if m and not CODE.search(line):
        return f"SEM{int(m.group(1))}"  # relative: resolved against the entry year when the student gives it
    return None


def _join_wrapped(lines: list[str]) -> list[str]:
    """A PDF table gives a row whose course name wraps as several lines, its grade last: put the row on one line.
    Lines between (the rest of the name, a page footer) are dropped; line numbers are kept by leaving blanks."""
    out = list(lines)
    for i, line in enumerate(lines):
        if not _TABLE_ROW.match(line) or _ROW_END.search(line):
            continue
        for j in range(i + 1, min(i + 16, len(lines))):
            if _TABLE_ROW.match(lines[j]):
                break
            if _ROW_END.search(lines[j]):
                out[i] = f"{line} {lines[j].strip()}"
                out[i + 1:j + 1] = [""] * (j - i)
                break
    return out


def parse_lines(lines: list[str], grade_cfg: dict[str, Any], *, default_status_no_grade: str = "current"
                ) -> GradesheetExtraction:
    grades = {g.upper() for g in grade_cfg["points"]} | {g.upper() for g in grade_cfg["in_progress"]}
    fail = {g.upper() for g in grade_cfg["fail"]}
    in_prog = {g.upper() for g in grade_cfg["in_progress"]}
    out = GradesheetExtraction()
    term = ""
    is_summer = False
    in_non_course = False
    in_current = False
    seen: dict[tuple[str, str], int] = {}

    def _add_course(code: str, title: str, credits: Optional[float], grade: Optional[str],
                    row_term: str, no: int) -> None:
        if grade in fail:
            status = "backlog"
        elif grade is None or grade in in_prog:
            status = default_status_no_grade if grade is None else "current"
        else:
            status = "completed"
        if grade in in_prog:
            grade = None
        key = (code, row_term)
        row = CourseRow(code=code, title=title, credits=credits, grade=grade, term=row_term,
                        status=status, line_no=no)
        if key in seen:
            idx = seen[key]
            # A summer repeat maps to the preceding even semester; prefer a passing/newer non-fail attempt over a fail.
            if out.courses[idx].status == "backlog" and status != "backlog":
                out.courses[idx] = row
                out.warnings.append(f"line {no}: {code} repeated in {row_term or 'the same term'}; kept the non-failing attempt")
            else:
                out.warnings.append(f"line {no}: {code} repeated in {row_term or 'the same term'}; kept the first")
            return
        seen[key] = len(out.courses)
        out.courses.append(row)

    last_term = ""  # of the latest course row: a table prints a semester's SPI under its rows
    for no, line in enumerate(_join_wrapped(lines), 1):
        both = _CPI_SPI.search(line)
        if both and not CODE.search(line):
            out.cpi = float(both.group(1))
            if last_term:
                out.spi[last_term] = float(both.group(2))
            continue
        line = re.sub(r"^\s*#{1,6}\s+", "", line.replace("|", "  ").replace(r"\*", "*").replace("**", ""))
        if _NON_COURSE_SECTION.match(line):
            in_non_course = True
            in_current = False
            is_summer = False
            out.unparsed_lines += 1
            continue
        if re.match(r"^\s*[•\-*]?\s*Courses\s+completed\b", line, re.I):
            in_non_course = False
            in_current = False
            is_summer = False
            continue
        if _CURRENT_LIST.match(line):
            in_non_course = False
            in_current = True
            is_summer = False
            term = ""
        m_code = CODE.search(line)
        # Check programme metadata before term headers so "Programme / year ... Semester 9" isn't skipped or misread as a course section.
        if not in_non_course and not m_code and not SEM_HEAD.match(line) and not SUMMER_TERM_N.match(line):
            mp = PROGRAMME.search(line)
            if mp:
                if not out.programme_hint:
                    hint = _PROG_TAIL.sub("", mp.group(0)).strip(" ,:-·")
                    out.programme_hint = " ".join(hint.split())[:80]
                my = YEAR_N.search(line)
                if my and out.year_of_study is None:
                    out.year_of_study = int(my.group(1))
                ms = SEM_N.search(line)
                if ms and out.current_semester is None:
                    out.current_semester = int(ms.group(1))
                continue
        m_sum = SUMMER_TERM_N.match(line) if not in_non_course else None
        if m_sum:
            k = int(m_sum.group(1))
            t = f"SEM{2 * k}"
            out.warnings.append(f"'{m_sum.group(0).strip()}': the engines have no summer term; recorded as {t}")
            term = t
            in_current = False
            is_summer = True
            if t not in out.terms:
                out.terms.append(t)
            m = SPI.search(line)
            if m and t not in out.spi:
                out.spi[t] = float(m.group(1))
            if not m_code:
                continue
        else:
            t = _term_from(line, out.warnings)
            m_sem_head = SEM_HEAD.match(line)
            if m_sem_head and not in_non_course:
                if t is None:
                    t = f"SEM{int(m_sem_head.group(1))}"
                in_current = False
                is_summer = False
            if t and not in_non_course and (not m_code or m_sem_head):
                term = t
                is_summer = m_sem_head is None and "summer" in line.lower()  # each term header says which it is
                if t not in out.terms:
                    out.terms.append(t)
                m = SPI.search(line)
                if m and (not is_summer or t not in out.spi):
                    out.spi[t] = float(m.group(1))
                if not m_code:
                    continue
        m = CPI.search(line)
        if m and not in_non_course and (not m_code or "backlog" in line.lower()):
            v = float(m.group(1))
            if 0 <= v <= 10:
                out.cpi = v
            mc = EARNED_CR.search(line)
            if mc and out.earned_credits is None:
                out.earned_credits = float(mc.group(1))
            m2 = SPI.search(line)
            if m2 and term and (not is_summer or term not in out.spi):
                out.spi[term] = float(m2.group(1))
            continue
        m = SPI.search(line)
        if m and term:
            if not is_summer or term not in out.spi:
                out.spi[term] = float(m.group(1))
            if not m_code:
                continue
        if in_non_course or not m_code:
            out.unparsed_lines += 1
            continue
        pairs = list(_COURSE_GRADE_PAIR.finditer(line))
        if pairs:
            for pm in pairs:
                code = (pm.group(1) + pm.group(2)).upper()
                grade = None
                for tok in pm.group(3).replace(",", " ").split():
                    u = tok.strip("()[].,;").upper()
                    if u in grades:
                        grade = u
                        break
                _add_course(code, "", None, grade, term, no)
            continue
        if in_current:
            for cm in CODE.finditer(line):
                _add_course((cm.group(1) + cm.group(2)).upper(), "", None, None, "", no)
            continue
        code = (m_code.group(1) + m_code.group(2)).upper()
        rest = line[m_code.end():]
        # a term column may stand after the code or before it
        row_term = _term_from(rest, out.warnings) or _term_from(line[:m_code.start()], out.warnings) or term
        tokens = rest.replace(",", " ").split()
        grade = None
        for tok in reversed(tokens):
            u = tok.strip("()[].,;").upper()
            if u in grades:
                grade = u
                break
        nums = [float(x) for x in NUMBER.findall(ENGINE_TERM.sub(" ", AY_TERM.sub(" ", rest)))]
        credits = next((n for n in reversed(nums) if 0 < n <= 30), None)
        title_m = re.match(r"\s*[-:|]?\s*([A-Za-z][A-Za-z&,'()/.:\- ]{2,80}?)(?=\s+\d|\s+[A-Z][+*]?\s*$|\s*$|\s{2,})",
                           rest)
        title = title_m.group(1).strip() if title_m else ""
        _add_course(code, title, credits, grade, row_term, no)
        last_term = row_term
    return out


def check_catalogue(c: psycopg.Connection, ext: GradesheetExtraction) -> GradesheetExtraction:
    """Put each code in the spelling the engines use and fill a missing title / credits.

    A sheet code may differ from the KB's by its trailing letter (MTH111 vs MTH111M, MTH102A vs MTH102): the other
    spelling is looked up (resolve_code, D115). The engine KB's spelling (kb.course: what the planner and the
    assessment engine's topic links use) wins over the catalogue's, so a completed course is recognised as completed
    and not planned again; the sheet's own spelling is kept in ``sheet_code``. A code in neither is kept as written
    and listed as a pending reference."""
    if not ext.courses:
        return ext
    engine = {r["code"]: (r["title"], r["cr"]) for r in c.execute(
        "SELECT code, title, credits::float8 AS cr FROM kb.course WHERE invalid_at IS NULL").fetchall()}
    # catalogue credits are a jsonb breakdown; credits_total is the number (often empty in the source)
    catalogue = {r["code"]: (r["title"], r["cr"]) for r in c.execute(
        "SELECT code, title, credits_total::float8 AS cr FROM kb.catalogue_course WHERE invalid_at IS NULL").fetchall()}
    for r in ext.courses:
        hit, rows = resolve_code(r.code, engine), engine
        if hit not in rows:
            hit, rows = resolve_code(r.code, catalogue), catalogue
        r.in_catalogue = hit in rows
        if r.in_catalogue:
            if hit != r.code:
                ext.warnings.append(f"{r.code} recorded as {hit} ({'engine KB' if rows is engine else 'catalogue'} "
                                    "spelling)")
                r.sheet_code = r.code
                r.code = hit
            title, credits = rows[hit]
            r.title = r.title or (title or "")
            if r.credits is None and credits is not None:
                try:
                    r.credits = float(credits)
                except (TypeError, ValueError):
                    pass
        elif r.code not in ext.pending_references:
            ext.pending_references.append(r.code)
    return ext


def resolve_relative_terms(ext: GradesheetExtraction, entry_year: Optional[int]) -> None:
    """SEM3 -> YYYY-ODD once the entry year is known (semester 1 = Jul-Dec of the entry year)."""
    if not entry_year:
        return
    def conv(t: str) -> str:
        m = re.fullmatch(r"SEM(\d+)", t)
        if not m:
            return t
        n = int(m.group(1))  # semester 1 = Jul-Dec of the entry year; semester 2 = Jan-May of the next year
        return f"{entry_year + (n - 1) // 2}-ODD" if n % 2 else f"{entry_year + n // 2}-EVEN"
    for r in ext.courses:
        r.term = conv(r.term)
    ext.terms = [conv(t) for t in ext.terms]
    ext.spi = {conv(k): v for k, v in ext.spi.items()}
