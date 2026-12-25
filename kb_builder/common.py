"""Shared helpers: code normalisation, credit parsing, text cleanup, topic splitting, provenance."""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

# A course code as printed: "ChE212", "MTH 111", "SEE-627", "CS202M", "CHE667A", "DC - ES303"
CODE_TOKEN = r"[A-Za-z]{2,5}\s?-?\s?\d{3}[A-Za-z]{0,2}"
CODE_CELL = re.compile(rf"^(?:(?:DC|DE|OE|IC|SO)\s*[-–]\s*)?({CODE_TOKEN})$")
CODE_ANY = re.compile(rf"\b({CODE_TOKEN})\b")
# A code inside a template cell: "CHE212 (12)", "MTH 111 (6)", "CHE655 (12) /CHE668 (9)"
CODE_WITH_CREDITS = re.compile(rf"({CODE_TOKEN})\s*\(\s*(\d+(?:\s*-\s*\d+)?)\s*\)")
# A category slot inside a template cell: "DE-1 (9)", "OE-4 (9-13)", "UGP-2 (9)", "DEH-1 (9)", "MTB-3 (9)"
SLOT_WITH_CREDITS = re.compile(r"\b(DE|OE|DEH|UGP|MTB|ESO|SO|HSS|EME|DC|DM|MIN|PG)\s*-\s*([0-9IVX]+)\s*\(\s*(\d+(?:\s*-\s*\d+)?)\s*\)")
SCHEME = re.compile(r"\bSCHEME\s*-\s*(\d+)\s*([A-Z][A-Z-]*(?:\s*-?\s*I{1,3})?)?\s*\(\s*(\d+(?:\s*-\s*\d+)?)\s*\)")
NOT_CODES = {"SEM", "SEMESTER", "SCHEME", "SLOT", "PAGE", "CORE", "YEAR", "ROOM", "LAB", "TOTAL", "UGP", "DEH",
             "MTB", "OE", "DE", "HSS", "EME"}


def norm_code(raw: str) -> str:
    """'ChE 212' -> 'CHE212', 'SEE-627' -> 'SEE627', 'DC - ES303' -> 'ES303'."""
    s = raw.strip()
    m = CODE_CELL.match(s)
    if m:
        s = m.group(1)
    return re.sub(r"[\s-]", "", s).upper()


def is_code(cell: str) -> bool:
    s = clean(cell)
    if not CODE_CELL.match(s):
        return False
    return re.match(r"[A-Za-z]+", norm_code(s)).group(0) not in NOT_CODES


def clean(text: Optional[str]) -> str:
    """Join wrapped PDF lines, repair hyphenation across line breaks, collapse whitespace."""
    if not text:
        return ""
    t = text.replace("­", "").replace("ﬁ", "fi").replace("ﬂ", "fl")
    t = re.sub(r"(\w)-\n(\w)", r"\1\2", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip()


WORD = re.compile(r"[A-Za-z]+")


FUNCTION_WORDS = {"a", "an", "and", "as", "at", "by", "for", "from", "in", "into", "of", "on", "or", "the", "to",
                  "with", "via", "vs"}


def vocabulary(texts: Any) -> Counter:
    """Lower-cased word counts of a corpus (the syllabi of one catalogue): what a split title word is checked
    against."""
    out: Counter = Counter()
    for t in texts:
        out.update(w.lower() for w in WORD.findall(t or ""))
    return out


def rejoin_split_words(title: str, vocab: Counter) -> str:
    """Repair a word the PDF text layer split in two ("Opera tions", "Computer O rganisation", "Langu ages").
    The second token must start in lower case (titles are printed in title case, so a lower-case token is a
    fragment unless it is a function word), the joined word must occur in the syllabi, and more often than the
    fragment does on its own. "Data Base" and "Theory of Computation" stay as they are."""
    out: list[str] = []
    for tok in title.split(" "):
        prev = out[-1] if out else ""
        joined = (prev + tok).lower()
        if WORD.fullmatch(prev or "-") and WORD.fullmatch(tok) and tok[0].islower() \
                and tok.lower() not in FUNCTION_WORDS and vocab.get(joined, 0) > vocab.get(tok.lower(), 0):
            out[-1] = prev + tok
        else:
            out.append(tok)
    return " ".join(out)


@dataclass
class Credits:
    L: Optional[float] = None
    T: Optional[float] = None
    P: Optional[float] = None
    D: Optional[float] = None
    C: Optional[float] = None
    raw: str = ""
    flag: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v not in (None, "")}


CRED_RX = re.compile(r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*(?:-\s*(\d+(?:\.\d+)?)\s*)?"
                     r"(?:-?\s*[\[(]?\s*(\d+(?:\.\d+)?)\s*[\])]?)?")


def parse_credits(raw: str) -> Optional[Credits]:
    """'3-0-3-0-12', '3-0-3-0 (12)', '3-0-0-0(9)', '3-0-0-9' (no D: flagged), '[9]'."""
    s = clean(raw)
    m = CRED_RX.search(s)
    if not m:
        b = re.search(r"[\[(]\s*(\d+)\s*(?:credits?)?\s*[\])]", s, re.I)
        return Credits(C=float(b.group(1)), raw=s, flag="credits only") if b else None
    a, b_, c, d, e = m.groups()
    nums = [float(x) for x in (a, b_, c, d, e) if x is not None]
    if len(nums) == 5:
        return Credits(*nums, raw=s)
    if len(nums) == 4:
        # L-T-P-D(C) with the C in brackets, or L-T-P-C with D missing (seen in SEE)
        if re.search(r"[\[(]\s*\d", s):
            return Credits(nums[0], nums[1], nums[2], None, nums[3], raw=s, flag="no D component")
        return Credits(nums[0], nums[1], nums[2], 0.0, nums[3], raw=s, flag="4 numbers read as L-T-P-C")
    return Credits(raw=s, flag="unparsed")


REF_SPLIT = re.compile(r"\b(Course\s+References?|References?\s*(?:Books?)?|Reference\s+Books?|Text\s*Books?|"
                       r"Suggested\s+(?:Readings?|Books?)|Readings?)\s*[:\-–]", re.I)
PREREQ = re.compile(r"\b(?:Pre-?\s?requisites?(?:\s*(?:and|&|/)\s*Co-?\s?requisites?)?|Prereq\.?)\s*(?:,\s*if\s+any)?"
                    r"\s*[:\-–]?\s*(.{0,240}?)(?=(?:\.\s+[A-Z])|(?:\bCourse\s+(?:Content|Objective|Reference))|"
                    r"(?:\bObjectives?\b)|$)", re.I)


def split_content(text: str) -> tuple[str, str]:
    """(syllabus content, references)."""
    m = REF_SPLIT.search(text)
    if not m:
        return text.strip(), ""
    return text[:m.start()].strip(), text[m.end():].strip()


def prerequisites(text: str) -> Optional[dict[str, Any]]:
    """Only what the catalogue states: the raw sentence and the course codes in it."""
    m = PREREQ.search(text)
    if not m:
        return None
    raw = m.group(1).strip(" ,;.")
    codes = sorted({norm_code(c) for c in CODE_ANY.findall(raw)
                    if re.match(r"[A-Za-z]+", norm_code(c)).group(0) not in NOT_CODES})
    none = bool(re.match(r"^(none|nil|no\b|not applicable|na\b|-)", raw, re.I))
    return {"raw": raw, "codes": codes, "none_stated": none and not codes}


def split_topics(body: str) -> list[str]:
    """Split a syllabus paragraph into topics on ; , . outside parentheses; keep 'Heading:' as a topic."""
    parts, buf, depth = [], [], 0
    for i, ch in enumerate(body):
        depth += (ch == "(") - (ch == ")")
        nxt = body[i + 1] if i + 1 < len(body) else " "
        if depth <= 0 and (ch in ";," or (ch == "." and (nxt.isspace() or nxt.isupper()))):
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    out: list[str] = []
    for p in parts:
        for piece in re.split(r"\s+-\s+", p):
            piece = piece.strip(" .\n\t")
            if ":" in piece:
                head, _, tail = piece.partition(":")
                out += [x.strip(" .") for x in (head, tail) if len(x.strip(" .")) >= 3]
            elif len(piece) >= 3:
                out.append(piece)
    cleaned = []
    for t in out:
        t = re.sub(r"^(?:\(?[0-9ivx]{1,4}[.)]|[a-z][.)])\s*", "", t)   # leading "1." "ii)" "a)"
        t = re.sub(r"\s+(?:[a-z]|[0-9]{1,2})[.)]?$", "", t).strip(" .")  # trailing enumerator "... a"
        if len(t) >= 3 and not re.fullmatch(r"(course\s+)?(contents?|syllabus|topics|outline|units?\s*\d*)", t, re.I):
            cleaned.append(t)
    seen: set[str] = set()
    return [t for t in cleaned if not (t.lower() in seen or seen.add(t.lower()))]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class Issue:
    severity: str          # ERROR | WARN | INFO
    check: str
    message: str
    source: str = ""

    def as_dict(self) -> dict[str, str]:
        return self.__dict__


@dataclass
class Issues:
    rows: list[Issue] = field(default_factory=list)

    def add(self, severity: str, check: str, message: str, source: str = "") -> None:
        self.rows.append(Issue(severity, check, message, source))
