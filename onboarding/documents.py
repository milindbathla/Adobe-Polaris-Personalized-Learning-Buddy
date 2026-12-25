"""Local text extraction and redaction. By default: no network, no OCR, no model.

The raw file and its raw text never leave this module: callers get redacted lines plus counts of what was removed
(CLAUDE.md section 2: synthetic students only, no PII).

A PDF with no text layer (a scan) is read only when OCR is opted into. ``ONBOARDING_OCR=local`` reads it on this
machine (RapidOCR, models inside the package: nothing leaves, D105). ``ONBOARDING_OCR=mistral`` reads it with Mistral
OCR (flashcards.ocr). Privacy consequence of ``mistral``: the file is sent AS IS, before any redaction, to an outside service,
so the name, roll number and everything else on the page leave this machine. Through OpenRouter that is OpenRouter,
Mistral OCR and the small carrier model that is handed the parsed text. The OCR text is redacted like any other and
is not cached. Redaction relies on labels ("Name:"): a name that OCR puts away from its label is not recognised."""
from __future__ import annotations

import hashlib
import io
import math
import os
import re
import statistics
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from xml.etree import ElementTree

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
URL = re.compile(r"\b(?:https?://|www\.)\S+|\b(?:github|gitlab|linkedin|kaggle|behance)\.com/\S*", re.I)
# Mobile numbers as people write them (+91 98765 43210, 9876543210). Not "any 10 digits with spaces": a gradesheet's
# L-T-P-credit columns next to a year would match that.
PHONE = re.compile(r"(?:\+\d{1,3}[\s-]?)?(?<![\d-])[6-9]\d{4}[\s-]?\d{5}(?![\d-])")
# "|" and "*" between label and value: OCR returns tables and bold labels as Markdown
ROLL = re.compile(r"\b(?:roll\s*(?:no\.?|number)?|enrol(?:l)?ment\s*(?:no\.?|number)?|student\s*id)[\s:|*\-]*[^\s|*]+",
                  re.I)
LONG_NUMBER = re.compile(r"(?<![\d.])\d{6,}(?![\d.])")  # roll / registration numbers
NAME_LINE = re.compile(r"^[\s|,;/]*(?:name|student(?:'s)?\s+name|father'?s?\s+name|mother'?s?\s+name|guardian)\s*[:\-|]",
                       re.I)
DOB_LINE = re.compile(r"^[\s|,;/]*(?:date\s+of\s+birth|dob|address|gender|nationality|category)\s*[:\-|]", re.I)


@dataclass
class Document:
    sha256: str
    ext: str
    size: int
    lines: list[str] = field(default_factory=list)   # redacted
    redactions: dict[str, int] = field(default_factory=dict)
    readable: bool = True
    message: str = ""


def _ext(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    return "\n".join((p.extract_text() or "") for p in reader.pages)


def _docx_text(data: bytes) -> str:
    """DOCX is a zip with word/document.xml: paragraphs are w:p, text runs w:t. Standard library only."""
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ElementTree.fromstring(z.read("word/document.xml"))
    paras = []
    for p in root.iter(f"{ns}p"):
        paras.append("".join(t.text or "" for t in p.iter(f"{ns}t")))
    return "\n".join(paras)


def _flashcards_ocr():
    pkg = str(Path(__file__).resolve().parent.parent / "flashcards")  # flashcards is not installed
    if pkg not in sys.path:
        sys.path.append(pkg)
    from flashcards import ocr
    return ocr


def _rows(boxes, texts) -> list[str]:
    """OCR boxes to table rows, after taking out the page's tilt: grouped by raw height, a sheet scanned 2 degrees off
    mixes the grades and credits of neighbouring rows. A box is four (x, y) corners from top left, clockwise."""
    wide = [b for b in boxes if b[1][0] - b[0][0] > 3 * math.dist(b[0], b[3])] or boxes
    tilt = statistics.median(math.atan2(b[1][1] - b[0][1], b[1][0] - b[0][0]) for b in wide)
    items = []
    for b, text in zip(boxes, texts):
        x, y = sum(p[0] for p in b) / 4, sum(p[1] for p in b) / 4
        items.append((y * math.cos(tilt) - x * math.sin(tilt), x * math.cos(tilt) + y * math.sin(tilt),
                      math.dist(b[0], b[3]), text))
    rows: list[list] = []
    for item in sorted(items):
        if not rows or item[0] - rows[-1][-1][0] > 0.6 * item[2]:
            rows.append([])
        rows[-1].append(item)
    return ["  ".join(i[3] for i in sorted(row, key=lambda i: i[1])) for row in rows]


def _local_ocr_text(data: bytes) -> str:
    """RapidOCR of a scanned PDF, on this machine."""
    ocr = _flashcards_ocr()
    lines: list[str] = []
    for image in ocr.render_pages(data, "scan.pdf", dpi=300, max_side=3600):
        with ocr.PDF_LOCK:  # one shared session, not safe from several threads
            result = ocr._rapid_engine()(image)
        if result.txts:
            lines += _rows(result.boxes, result.txts)
    return "\n".join(lines)


def _ocr_text(data: bytes) -> str:
    """Mistral OCR of a scanned PDF. The file leaves this machine unredacted (see the module docstring)."""
    MistralEngine = _flashcards_ocr().MistralEngine
    key = os.environ.get("OPENROUTER_API_KEY")
    if key and not os.environ.get("MISTRAL_API_KEY"):
        base = os.environ.get("WORKBOOK_OCR_API_BASE", "https://openrouter.ai/api/v1")
        engine = MistralEngine(api_key=key, api_base=base, use_cache=False)
        engine.via_openrouter, engine.api_key, engine.api_base = True, key, base  # never the direct Mistral API
    else:
        engine = MistralEngine(use_cache=False)
    return "\n".join(p.text for p in engine.parse(data, "scan.pdf"))


def _unmarked(line: str) -> str:
    """OCR returns Markdown: drop bold marks, escapes and leading heading / list marks (a single "*" stays: A*)."""
    return re.sub(r"^[\s#>*_\-]+", "", line.replace("**", "").replace("\\", ""))


def redact_line(line: str, counts: dict[str, int]) -> Optional[str]:
    """Drop identity lines entirely; strip emails, URLs, phones and long numbers from the rest."""
    def identity(s: str) -> bool:
        return bool(NAME_LINE.search(s) or DOB_LINE.search(s))

    if identity(line):
        counts["identity_line"] = counts.get("identity_line", 0) + 1
        return None
    for key, pat in (("email", EMAIL), ("url", URL), ("roll_number", ROLL), ("phone", PHONE),
                     ("long_number", LONG_NUMBER)):
        # a link becomes a marker: the resume parser still learns that an output was linked, not where
        line, n = pat.subn(" [link] " if key == "url" else " ", line)
        if n:
            counts[key] = counts.get(key, 0) + n
    if identity(line):  # "Roll Number: 123 Student Name: X": the name label is first only once the roll is gone
        counts["identity_line"] = counts.get("identity_line", 0) + 1
        return None
    line = " ".join(line.split())
    return line or None


def read(filename: str, data: bytes, *, allowed: list[str], max_bytes: int, drop_header_lines: int = 0) -> Document:
    """Extract and redact. ``drop_header_lines`` removes the first N non-empty lines (a resume's name block)."""
    ext = _ext(filename)
    doc = Document(sha256=hashlib.sha256(data).hexdigest(), ext=ext, size=len(data))
    if ext not in allowed:
        doc.readable, doc.message = False, f"File type .{ext or '?'} is not supported here; use {', '.join(allowed)}."
        return doc
    if len(data) > max_bytes:
        doc.readable, doc.message = False, f"File is larger than {max_bytes // 1_000_000} MB."
        return doc
    try:
        if ext == "pdf":
            text = _pdf_text(data)
        elif ext == "docx":
            text = _docx_text(data)
        else:
            text = data.decode("utf-8", errors="replace")
    except Exception as e:  # noqa: BLE001  a corrupt file is the student's to fix, not a server error
        doc.readable, doc.message = False, f"Could not read the file ({type(e).__name__})."
        return doc
    raw = [ln for ln in text.splitlines() if ln.strip()]
    mode = os.environ.get("ONBOARDING_OCR", "").strip().lower()
    if not raw and ext == "pdf" and mode in ("local", "mistral"):
        try:
            ocr_text = _local_ocr_text if mode == "local" else _ocr_text  # a failed local read is never sent out
            raw = [ln for ln in map(_unmarked, ocr_text(data).splitlines()) if ln.strip()]
        except Exception as e:  # noqa: BLE001  not installed, no key, a refused call: the student can still type it
            doc.readable, doc.message = False, f"Could not read the scan ({type(e).__name__}); please type it."
            return doc
    if not raw:
        doc.readable = False
        doc.message = "No text found in this file; please type it."
        return doc
    if drop_header_lines:
        doc.redactions["header_line"] = min(drop_header_lines, len(raw))
        raw = raw[drop_header_lines:]
    for ln in raw:
        r = redact_line(ln, doc.redactions)
        if r:
            doc.lines.append(r)
    return doc
