"""Department question sheets -> kb.source_question (migration 0015, decision D34,
xls/question_bank/SOURCE_QUESTION_SCHEMA.md).

    python -m backend.app.ingest.source_questions load [--dry-run] [--dept CHE ...]   (make question-bank[-dry])

Source: the workbooks listed in data/seed/question_bank/sources.json, read from local files only. One ingest_run per
file. A question tab is a tab whose header row holds the required headers (``Q No.``, ``Question Statement``); the
course codes come from the tab name (``AE361_462_Struct2_Design2`` -> AE361, AE462) and the title from the workbook's
overview tab. Other tabs (overview, notes, a textbook index with no question text) are listed as skipped.

Rows load as the sheet gives them, with ``source_kind = dept_sheet`` and ``course_kind = catalogue``:

* no question text and no link: reject;
* a ``Problem Type`` whose first word is not in the config's ``type_words``: reject (add it and re-run);
* a course code the catalogue lacks: loads as ``pending_reference``, warning (CLAUDE.md 9.1);
* a topic that matches no syllabus topic of the course: loads with ``topic_matched = ''``, warning (one per tab);
* the same normalised text twice in one course: the first row is kept, the others go to ``extra.duplicate_rows``;
* no answer: loads with ``answer_status = missing``.

``question_id`` is ``sheet:<dept>:<hash of tab and Q No.>``, so it names the question's place in the sheet: a
corrected answer is an update of the same row, and a reload of the same file changes nothing. Upserts are scoped to
``source_kind = dept_sheet`` and the file's department, so a reload never touches another source's rows; a
question missing from a new version of the file is invalidated, never deleted, and an admin edit is never
overwritten (it counts as a conflict). ``serve_verbatim`` stays false: the loader never decides a question may be
shown as it is. Nothing here fetches a link.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.app.ingest.xlsx import Sheet, read_workbook
from backend.app.seed.recommender import Run, file_hash
from recommendation_system.src.pg_store import Entity, PgStore, WriteCounts

REPO = Path(__file__).resolve().parents[3]
CONFIG = REPO / "data" / "seed" / "question_bank" / "sources.json"
THRESHOLDS = REPO / "config" / "thresholds.yaml"
PARTITION = "question_bank"

_CODE = re.compile(r"([A-Z]{2,4})(\d{3}[A-Z]?)")    # AE201M, ESO206, CHE251
_NUM = re.compile(r"\d{3}[A-Z]?")                   # the "462" of AE361_462
_INT = re.compile(r"\s*(\d+)(?:\.0+)?\s*")
# label cells on a sheet's first row, outside the question table, that describe its textbook index (the CHE tabs)
_INDEX_LABELS = {"verified source": "book", "textbook": "book", "also in": "also_in"}


class SourceQuestion(BaseModel):
    """One row of kb.source_question. The migration's checks, as a contract: rows are validated before upsert."""
    model_config = ConfigDict(extra="forbid")

    question_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]+$")
    source_kind: Literal["dept_sheet", "nptel_assignment"]
    source_file: str
    source_sheet: Optional[str] = None
    source_row: Optional[int] = Field(default=None, gt=0)
    course_kind: Literal["catalogue", "nptel"] = "catalogue"
    course_ref: str = ""
    reference_status: Literal["resolved", "pending_reference"]
    course_title: str = ""
    dept: str = ""
    week: Optional[int] = Field(default=None, gt=0)
    lecture_number: Optional[int] = Field(default=None, gt=0)
    topic: str = ""
    subtopic: str = ""
    topic_matched: str = ""
    question_text: str = ""
    text_hash: Optional[str] = None
    question_type: Literal["mcq_single", "mcq_multi", "numeric", "short_text", "descriptive", "code", "unknown"]
    options: list[str] = Field(default_factory=list)
    answer: str = ""
    solution: str = ""
    difficulty: Optional[int] = Field(default=None, ge=1, le=3)
    bloom_level: Optional[int] = Field(default=None, ge=1, le=6)
    content_status: Literal["text", "link_only", "incomplete"]
    answer_status: Literal["given", "missing", "verified"]
    serve_verbatim: bool = False
    source_url: Optional[str] = None
    extra: dict[str, Any] = Field(default_factory=dict)
    ord: int = 0

    def model_post_init(self, _: Any) -> None:
        if self.content_status == "text" and not self.question_text:
            raise ValueError("content_status text needs question_text")
        if self.content_status == "link_only" and not self.source_url:
            raise ValueError("content_status link_only needs source_url")
        if self.source_kind == "nptel_assignment" and self.course_kind != "nptel":
            raise ValueError("an nptel_assignment row must have course_kind nptel")


_JSONB_FIELDS = {"options"}
QUESTION = Entity("kb.source_question", SourceQuestion, "question_id", {
    f: ("jsonb" if f in _JSONB_FIELDS else "scalar")
    for f in SourceQuestion.model_fields if f not in ("question_id", "extra", "ord")})


# ====================================================================== pure helpers
def tunables(path: Path = THRESHOLDS) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["ingest"]["question_bank"]


def norm(text: str) -> str:
    """Lower case, NFKC, whitespace collapsed: the form hashes and topic matches compare."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).strip().lower()


def text_hash(text: str) -> Optional[str]:
    t = norm(text)
    return hashlib.sha256(t.encode()).hexdigest()[:16] if t else None


def to_int(value: str) -> Optional[int]:
    m = _INT.fullmatch(value or "")
    return int(m.group(1)) if m else None


def tab_courses(name: str, overrides: dict[str, list[str]]) -> list[str]:
    """Course codes a tab name carries: ``CHM303_CHM401`` -> [CHM303, CHM401], ``AE241_341_Propulsion`` -> [AE241,
    AE341], ``EE301_DSP_EM`` -> [EE301]. The config's ``tab_courses`` wins for a tab the pattern misreads."""
    if name in overrides:
        return list(overrides[name])
    parts = name.strip().split("_")
    m = _CODE.fullmatch(parts[0])
    if not m:
        return []
    out = [parts[0]]
    for p in parts[1:]:
        if _NUM.fullmatch(p):
            out.append(m.group(1) + p)
        elif _CODE.fullmatch(p):
            out.append(p)
        else:
            break
    return out


def type_index(cfg: dict[str, Any]) -> dict[str, str]:
    return {w.lower(): qt for qt, words in cfg["type_words"].items() for w in words}


def question_type(raw: str, words: dict[str, str]) -> Optional[str]:
    """``Problem Type`` -> question_type by its first word ("Proof / Computation" -> proof -> descriptive). Empty is
    ``unknown``; a first word not in the map is None (the row is rejected)."""
    if not raw.strip():
        return "unknown"
    return words.get(re.split(r"\s*/\s*", raw.strip().lower())[0].strip())


class TopicMatcher:
    """A sheet topic -> the course's syllabus topic it names (kb.catalogue_course.topics). Exact, then containment
    (shorter side at least ``topic_contain_min_chars``), then the best difflib ratio at or above
    ``topic_match_min``."""

    def __init__(self, topics: dict[str, list[str]], tun: dict[str, Any]):
        self.topics = {code: [(t, norm(t)) for t in ts if norm(t)] for code, ts in topics.items()}
        self.min_ratio = float(tun["topic_match_min"])
        self.min_chars = int(tun["topic_contain_min_chars"])
        self._cache: dict[tuple[str, str], tuple[str, str, float]] = {}

    def match(self, code: str, topic: str) -> tuple[str, str, float]:
        """(syllabus topic, method, score); ('', '', 0.0) for no match."""
        t = norm(topic)
        key = (code, t)
        if key not in self._cache:
            self._cache[key] = self._match(self.topics.get(code, []), t)
        return self._cache[key]

    def _match(self, cands: list[tuple[str, str]], t: str) -> tuple[str, str, float]:
        if not t or not cands:
            return "", "", 0.0
        for orig, n in cands:
            if n == t:
                return orig, "exact", 1.0
        contains = [(orig, difflib.SequenceMatcher(None, n, t).ratio()) for orig, n in cands
                    if min(len(n), len(t)) >= self.min_chars and (n in t or t in n)]
        if contains:
            orig, r = max(contains, key=lambda x: x[1])
            return orig, "contains", round(r, 3)
        best: tuple[str, str, float] = ("", "", 0.0)
        for orig, n in cands:
            sm = difflib.SequenceMatcher(None, n, t)
            if sm.real_quick_ratio() < self.min_ratio or sm.quick_ratio() < self.min_ratio:
                continue
            r = sm.ratio()
            if r >= self.min_ratio and r > best[2]:
                best = (orig, "fuzzy", r)
        return best[0], best[1], round(best[2], 3)


def _col_index(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + ord(ch) - 64
    return n


def _col_letter(i: int) -> str:
    s = ""
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def header_of(sheet: Sheet, cfg: dict[str, Any]) -> tuple[Optional[int], dict[str, str], Optional[str]]:
    """(header row, column letter -> field, warning). The table is the run of known headers from column A; it ends
    at the first header the config does not know (the CHE tabs keep a textbook index to the right of it)."""
    known: dict[str, str] = cfg["headers"]
    required = set(cfg["required_headers"])
    for n in sorted(sheet.rows)[:5]:
        cells = {c: v.strip().lower() for c, v in sheet.rows[n].items() if v.strip()}
        if required <= set(cells.values()):
            cols: dict[str, str] = {}
            for i in range(1, max(map(_col_index, cells)) + 1):
                h = cells.get(_col_letter(i), "")
                if h not in known:
                    break
                cols[_col_letter(i)] = known[h]
            return n, cols, None
        if cells == {"A": "q no."}:  # header row lost its other cells (CS202M): the sheets' common column order
            cols = {_col_letter(i + 1): known[h] for i, h in enumerate(cfg["default_header"])}
            return n, cols, "header row has only 'Q No.'; used the default column order"
    return None, {}, None


def textbook_index(sheet: Sheet, header_row: int, main: set[str]) -> dict[int, dict[str, Any]]:
    """Q No. -> its textbook exercise, from the index some tabs keep beside the questions (columns past the table:
    a label row such as ``Verified source | <book>``, then a ``Q No. | Topic | Chapter | Textbook exercise | Printed
    page`` table)."""
    meta: dict[str, str] = {}
    first = sheet.rows.get(header_row, {})
    for col, label in first.items():
        key = _INDEX_LABELS.get(label.strip().lower())
        if col not in main and key:
            value = first.get(_col_letter(_col_index(col) + 1), "").strip()
            if value:
                meta[key] = value
    head_row = head_col = None
    for n in sorted(r for r in sheet.rows if header_row <= r <= header_row + 10):
        for col, v in sheet.rows[n].items():
            if col not in main and v.strip().lower() == "q no.":
                head_row, head_col = n, col
                break
        if head_row:
            break
    if head_row is None:
        return {}
    start = _col_index(head_col)
    heads = {}
    for i in range(start + 1, start + 10):
        h = sheet.rows[head_row].get(_col_letter(i), "").strip()
        if not h:
            break
        heads[_col_letter(i)] = re.sub(r"[^a-z0-9]+", "_", h.lower()).strip("_")
    out: dict[int, dict[str, Any]] = {}
    for n in sorted(r for r in sheet.rows if r > head_row):
        q = to_int(sheet.rows[n].get(head_col, ""))
        if q is None or q in out:
            continue
        rec = {k: sheet.rows[n].get(c, "").strip() for c, k in heads.items()}
        out[q] = {**meta, **{k: v for k, v in rec.items() if v}}
    return out


def titles_of(sheets: dict[str, Sheet], cfg: dict[str, Any]) -> dict[str, str]:
    """Tab name or course code -> title, from the workbook's overview tabs ("Overview", "<dept> DC Full Topics")."""
    oc = cfg["overview_sheets"]
    out: dict[str, str] = {}
    for sh in sheets.values():
        first = sh.rows.get(min(sh.rows), {}) if sh.rows else {}
        cells = {c: v.strip().lower() for c, v in first.items()}
        code_col = next((c for c, v in cells.items() if v in oc["code_headers"]), None)
        title_col = next((c for c, v in cells.items() if v == oc["title_header"]), None)
        if not code_col or not title_col:
            continue
        for n in sorted(sh.rows)[1:]:
            code, title = sh.rows[n].get(code_col, "").strip(), sh.rows[n].get(title_col, "").strip()
            if code and title:
                out.setdefault(code, title)
    return out


def build(rel: str, sheets: dict[str, Sheet], entry: dict[str, Any], cfg: dict[str, Any],
          catalogue: dict[str, list[str]], tun: dict[str, Any]
          ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """(table rows, issues, summary) for one workbook. Pure: tested without a database. ``catalogue``: course code
    -> syllabus topics. Each issue is {row, key, reason, level: reject | warning}."""
    dept, kind = entry["dept"], cfg["source_kind"]
    words = type_index(cfg)
    matcher = TopicMatcher(catalogue, tun)
    titles = titles_of(sheets, cfg)
    issues: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    by_hash: dict[tuple[str, str], dict[str, Any]] = {}
    ids: set[str] = set()
    summary: dict[str, Any] = {"question_tabs": 0, "question_rows": 0, "skipped_tabs": [], "empty_tabs": [],
                               "pending_courses": [], "duplicates": 0, "topic_unmatched": 0,
                               "by_type": {}, "by_course": {}, "answer_missing": 0}

    def issue(level: str, row: Optional[int], key: str, reason: str) -> None:
        issues.append({"row": row, "key": key, "reason": reason, "level": level})

    for tab_no, (name, sh) in enumerate(sheets.items()):
        hrow, cols, hwarn = header_of(sh, cfg)
        if hrow is None:
            summary["skipped_tabs"].append(name)
            continue
        summary["question_tabs"] += 1
        if hwarn:
            issue("warning", hrow, name, hwarn)
        index = textbook_index(sh, hrow, set(cols))
        codes = tab_courses(name, cfg.get("tab_courses", {}))
        resolved = [c for c in codes if c in catalogue]
        course = (resolved or codes or [""])[0]
        status = "resolved" if course in catalogue else "pending_reference"
        if status == "pending_reference":
            summary["pending_courses"].append(course or name)
            issue("warning", None, name, f"pending_reference: course {course or '(none in tab name)'} is not in the "
                                         "catalogue (kb.catalogue_course)")
        title = titles.get(name) or titles.get(course, "")
        n_rows = unmatched = 0
        for r in sorted(x for x in sh.rows if x > hrow):
            cells = sh.rows[r]
            f = {fld: cells.get(col, "").strip() for col, fld in cols.items()}
            if not any(f.values()):
                continue  # beside-the-table rows (the textbook index runs past the questions)
            n_rows += 1
            q_no = to_int(f.get("q_no", ""))
            text, url = f.get("question_text", ""), f.get("source_url", "") or None
            where = f"{name}!{r}"
            if not text and not url:
                issue("reject", r, where, "no question text and no link")
                continue
            raw_type = f.get("problem_type", "")
            qtype = question_type(raw_type, words)
            if qtype is None:
                if to_int(raw_type) is not None:  # CHE261 / CHE352 rows 102-103: index cells in the question columns
                    issue("reject", r, where, f"problem type is a number ({raw_type!r}): the row's cells look "
                                              "shifted, not a question")
                else:
                    issue("reject", r, where, f"unknown problem type {raw_type!r}: add its first word to type_words "
                                              "in data/seed/question_bank/sources.json")
                continue
            options = [o.strip() for o in re.split(r"\n|;", f.get("options", "")) if o.strip()]
            if options and qtype not in ("mcq_single", "mcq_multi"):
                qtype = "mcq_single"  # options present means MCQ (the schema doc's rule)
            diff_raw = f.get("difficulty", "")
            difficulty = (to_int(diff_raw) or cfg["difficulty_words"].get(diff_raw.lower())) if diff_raw else None
            topic = f.get("topic", "")
            matched, method, score = matcher.match(course, topic) if status == "resolved" else ("", "", 0.0)
            if topic and not matched:
                unmatched += 1
            answer, solution = f.get("answer", ""), f.get("solution", "")
            ident = f"{name}|{q_no}" if q_no is not None else f"{name}|row{r}"
            qid = f"sheet:{dept}:{hashlib.sha1(ident.encode()).hexdigest()[:12]}"
            if qid in ids:  # a repeated Q No. in one tab: fall back to the row number
                issue("warning", r, where, f"Q No. {q_no} repeated in the tab; keyed by row")
                qid = f"sheet:{dept}:{hashlib.sha1(f'{name}|row{r}'.encode()).hexdigest()[:12]}"
            extra: dict[str, Any] = {k: v for k, v in {
                "q_no": q_no, "reference": f.get("reference", ""), "problem_type_raw": raw_type,
                "difficulty_raw": diff_raw, "textbook_index": index.get(q_no) if q_no is not None else None,
                "tab_courses": codes if len(codes) > 1 else None,
                "topic_match": {"method": method, "score": score} if matched else None}.items() if v}
            h = text_hash(text)
            if h and (course, h) in by_hash:
                kept = by_hash[(course, h)]
                kept["extra"].setdefault("duplicate_rows", []).append({"sheet": name, "row": r, "q_no": q_no})
                summary["duplicates"] += 1
                issue("warning", r, where, f"same text as {kept['source_sheet']}!{kept['source_row']}; kept the first")
                continue
            try:
                rec = SourceQuestion(
                    question_id=qid, source_kind=kind, source_file=rel, source_sheet=name, source_row=r,
                    course_kind="catalogue", course_ref=course, reference_status=status, course_title=title,
                    dept=dept, topic=topic, subtopic=f.get("subtopic", ""), topic_matched=matched,
                    question_text=text, text_hash=h, question_type=qtype, options=options, answer=answer,
                    solution=solution, difficulty=difficulty,
                    content_status="text" if text else "link_only",
                    answer_status="given" if answer or solution else "missing", serve_verbatim=False,
                    source_url=url, extra=extra,
                    # by place in the workbook, so a dropped question does not renumber the rows after it
                    ord=tab_no * 10000 + r).model_dump(mode="json")
            except ValidationError as e:
                issue("reject", r, where, f"invalid row: {e.errors()[0]['msg']}")
                continue
            ids.add(qid)
            rows.append(rec)
            if h:
                by_hash[(course, h)] = rec
            summary["by_type"][qtype] = summary["by_type"].get(qtype, 0) + 1
            summary["by_course"][course] = summary["by_course"].get(course, 0) + 1
            summary["answer_missing"] += rec["answer_status"] == "missing"
        summary["question_rows"] += n_rows
        if not n_rows:
            summary["empty_tabs"].append(name)
        if unmatched and status == "resolved":
            summary["topic_unmatched"] += unmatched
            issue("warning", None, name, f"{unmatched} of {n_rows} rows: topic matches no syllabus topic of {course}")
    summary["loaded"] = len(rows)
    summary["rejected"] = sum(i["level"] == "reject" for i in issues)
    summary["warnings"] = sum(i["level"] == "warning" for i in issues)
    return rows, issues, summary


# ====================================================================== load
def catalogue_topics(store: PgStore) -> dict[str, list[str]]:
    return {r["code"]: list(r["topics"] or []) for r in store.conn().execute(
        "SELECT code, topics FROM kb.catalogue_course WHERE invalid_at IS NULL")}


def load(store: PgStore, *, config: Path = CONFIG, repo: Path = REPO, dry_run: bool = False,
         depts: Optional[list[str]] = None, tun: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """One ingest_run per present file. Returns {missing, runs: {source_key: run}, summary, kb_rebuilt}."""
    cfg = json.loads(config.read_text(encoding="utf-8"))
    tun = tun or tunables()
    catalogue = catalogue_topics(store)
    out: dict[str, Any] = {"missing": [], "runs": {}, "summary": {}, "kb_rebuilt": []}
    c = store.conn()
    for entry in cfg["files"]:
        if depts and entry["dept"] not in depts:
            continue
        path = repo / cfg["dir"] / entry["file"]
        rel = path.relative_to(repo).as_posix() if path.is_relative_to(repo) else str(path)
        if not path.exists():
            out["missing"].append(rel)  # reported, not raised: the folder may not hold every sheet yet
            continue
        run = Run(store, entry["source_key"], rel, file_hash([path, config]), dry_run, origin="ingest")
        try:
            sheets = read_workbook(path)
        except Exception as e:  # noqa: BLE001  an unreadable file fails its run, recorded, not a crash
            run.rejects.append({"row": None, "key": entry["file"], "reason": f"cannot read source: {e}",
                                "level": "reject"})
            out["runs"][entry["source_key"]] = run.finish(WriteCounts(), failed=str(e))
            continue
        rows, issues, summary = build(rel, sheets, entry, cfg, catalogue, tun)
        run.rows_read = summary["question_rows"]
        run.rejects += issues
        counts = WriteCounts()
        with c.transaction(force_rollback=dry_run):
            # scoped to this loader's rows of this department: other sources and other files are never touched.
            # An empty parse must not invalidate what an earlier run loaded.
            store._upsert(c, QUESTION, rows, counts, origin="ingest", run_id=run.id, source_type=cfg["source_type"],
                          full=bool(rows), where={"source_kind": cfg["source_kind"], "dept": entry["dept"]})
        out["runs"][entry["source_key"]] = run.finish(counts)
        out["summary"][entry["source_key"]] = summary
        if counts.changed and not dry_run:  # one change event per run, never one per row (CLAUDE.md 9.2)
            out["kb_rebuilt"].append({"partition": PARTITION, "source_key": entry["source_key"],
                                      "by_table": counts.by_table})
    return out


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url

    ap = argparse.ArgumentParser(prog="backend.app.ingest.source_questions")
    ap.add_argument("cmd", choices=["load"])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--dept", action="append", help="load only this department (repeatable)")
    ap.add_argument("-v", "--verbose", action="store_true", help="print every issue, not only rejects")
    a = ap.parse_args(argv)
    store = PgStore(database_url())
    try:
        out = load(store, dry_run=a.dry_run, depts=a.dept)
    finally:
        store.close()
    for key, r in out["runs"].items():
        s = out["summary"].get(key, {})
        print(f"{key}: +{r['inserted']} ~{r['updated']} ={r['unchanged']} -{r['invalidated']} "
              f"conflicts {r['conflicts']} rejected {s.get('rejected', r['rejected'])} "
              f"warnings {s.get('warnings', 0)} ({r['status']}{', dry run' if a.dry_run else ''})")
        for x in r["rejects"]:
            if a.verbose or x.get("level") == "reject":
                print(f"  {x.get('level', 'reject')} {x['key']}: {x['reason']}")
    for p in out["missing"]:
        print(f"source missing (skipped): {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
