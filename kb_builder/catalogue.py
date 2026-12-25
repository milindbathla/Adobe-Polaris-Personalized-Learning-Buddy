"""Courses of Study PDF (one department, one catalogue year) -> courses, programme templates, credit tables,
CPI criteria and minors, each row carrying {file, page}.

The tables have ruled cells, so pdfplumber extracts them cell by cell. Rows are classified by content,
not by position, because column layouts vary across departments (4 to 13 columns, merged cells).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

import pdfplumber

from .common import (CODE_TOKEN, CODE_WITH_CREDITS, CRED_RX, SCHEME, SLOT_WITH_CREDITS, Issues, clean, is_code, norm_code,
                     parse_credits, prerequisites, split_content, split_topics)

SEM_HEADER = re.compile(r"^(Semester\s*\d+|Sem(?:ester)?\s*[IVX]+(?:\s*-\s*[IVX]+)?|Summer|Odd\s*Sem(?:ester)?|"
                        r"Even\s*Sem(?:ester)?|Sem\s*\d+|Year\s*\d+)\b", re.I)
TOTAL_CELL = re.compile(r"^\d{1,3}(?:\s*-\s*\d{1,3})?$")
CPI_RX = re.compile(r"CPI\s+criteri(?:a|on)\s+for\s+([A-Za-z.]+)\s*[:\-–]?\s*(?:above\s+|>=?\s*|of\s+)?(\d+(?:\.\d+)?)",
                    re.I)
MINOR_RX = re.compile(r"Minor\s+(?:degree\s+)?in\s+([A-Z][A-Za-z&,\- ]{2,80}?)\s*\n(.{0,600}?)"
                      r"(?=\n[^\n]*(?:Minor\s+in|Template|DEPARTMENT\s+OF)|\Z)", re.S)
GARBLED = re.compile(r"[a-z]\d[a-z]\d|\b[a-z]{1,2}\d{1,2}[a-z]")


def programme_type(title: str) -> str:
    t = re.sub(r"[-_]", " ", title.lower())
    rules = [("dual degree", "DD_B" if re.search(r"cat(?:egory)?[\s.-]*b\b", t) else
              "DD_A" if re.search(r"cat(?:egory)?[\s.-]*a\b", t) else "DD"),
             ("double major", "DOUBLE_MAJOR"), ("second major", "DOUBLE_MAJOR"), ("bth", "BT_HONOURS"),
             ("honours", "HONOURS"), ("btm", "BTM"), ("bsh", "BS_HONOURS"), ("bsm", "BSM"), ("minor", "MINOR"),
             ("m.tech", "MTECH"), ("mtech", "MTECH"), ("ms by research", "MS_R"), ("ms (r)", "MS_R"),
             ("m.sc", "MSC"), ("msc", "MSC"), ("phd", "PHD"), ("ph.d", "PHD"), ("mba", "MBA"),
             ("bt program", "BT"), ("btech", "BT"), ("b.tech", "BT"), ("bs program", "BS"), ("b.s.", "BS")]
    for key, value in rules:
        if key in t:
            return value
    return "OTHER"


def parse_template_cell(text: str) -> list[dict[str, Any]]:
    """'CHE655 (12) /CHE668 (9)' -> one ALTERNATIVE item; 'DE-1 (9)' -> SLOT; 'SCHEME-2 HSS-I (9-11)' -> SCHEME."""
    s = clean(text)
    if not s:
        return []
    items: list[dict[str, Any]] = []
    courses = [{"kind": "COURSE", "code": norm_code(c), "credits": cr.replace(" ", "")}
               for c, cr in CODE_WITH_CREDITS.findall(s)]
    if len(courses) > 1 and "/" in s:
        items.append({"kind": "ALTERNATIVE", "options": courses, "raw": s})
    else:
        items += [{**c, "raw": s} for c in courses]
    items += [{"kind": "SLOT", "slot_type": k, "index": i, "credits": cr.replace(" ", ""), "raw": s}
              for k, i, cr in SLOT_WITH_CREDITS.findall(s)]
    items += [{"kind": "SCHEME", "scheme": int(n), "label": (lab or "").strip(), "credits": cr.replace(" ", ""),
               "raw": s} for n, lab, cr in SCHEME.findall(s)]
    if not items:
        items.append({"kind": "TEXT", "raw": s})
    return items


class CatalogueParser:
    def __init__(self, path: Path, dept: str, year: str, issues: Issues):
        self.path, self.dept, self.year, self.issues = path, dept, year, issues
        self.src = f"{path.parent.name}/{path.name}"
        self.courses: list[dict[str, Any]] = []
        self.templates: list[dict[str, Any]] = []
        self.credit_tables: list[dict[str, Any]] = []
        self.cpi_criteria: list[dict[str, Any]] = []
        self.minors: list[dict[str, Any]] = []
        self.dept_name = ""

    # ------------------------------------------------------------------ main
    def parse(self) -> "CatalogueParser":
        with pdfplumber.open(self.path) as pdf:
            for pno, page in enumerate(pdf.pages, 1):
                text = page.extract_text() or ""
                if pno <= 2 and not self.dept_name:
                    m = re.search(r"institute-?\s*208016\s*\n\s*([A-Z][A-Z &,.()-]{3,80})", text)
                    self.dept_name = clean(m.group(1)) if m else ""
                self._page_facts(text, pno)
                for tbl in page.find_tables():
                    rows = [[c if c is not None else "" for c in r] for r in tbl.extract()]
                    if not rows:
                        continue
                    title = self._title_above(page, tbl.bbox)
                    self._table(rows, pno, title)
        self._finish()
        return self

    @staticmethod
    def _title_above(page: Any, bbox: tuple) -> str:
        top = bbox[1]
        if top < 5:
            return ""
        crop = page.crop((0, max(0, top - 70), page.width, top))
        lines = [clean(x) for x in (crop.extract_text() or "").split("\n") if clean(x)]
        for line in reversed(lines):
            if re.search(r"template|program|minor|major|degree|credit table|course structure", line, re.I):
                return line
        return lines[-1] if lines else ""

    # ------------------------------------------------------------------ classification
    def _table(self, rows: list[list[str]], pno: int, title: str) -> None:
        flat = [clean(c) for r in rows for c in r]
        if any(is_code(c) for r in rows for c in r[:3]) and (
                any(CRED_RX.search(clean(c)) for r in rows for c in r) or self._looks_like_course_rows(rows)):
            return self._course_table(rows, pno)
        if any(SEM_HEADER.match(c) for c in flat if c):
            return self._template_table(rows, pno, title)
        if any(re.search(r"course\s*type|institute\s+core", c, re.I) for c in flat):
            return self._credit_table(rows, pno, title)
        if self.templates and self.templates[-1].get("_open") and \
                any(CODE_WITH_CREDITS.search(c) or SLOT_WITH_CREDITS.search(c) for c in flat):
            return self._template_rows(self.templates[-1], rows, pno)  # template continues from the previous page
        if self.courses and len([c for c in flat if c]) >= 1 and not any(is_code(c) for c in flat):
            # a page that starts with the tail of the previous course's syllabus
            tail = " ".join(c for c in flat if c)
            if len(tail) > 20 and not re.search(r"template|semester", tail, re.I):
                self._append_content(tail, pno)

    @staticmethod
    def _looks_like_course_rows(rows: list[list[str]]) -> bool:
        """Code + title + a long syllabus cell, even when the credits cell is empty in the source."""
        for r in rows:
            cells = [clean(c) for c in r]
            if cells and is_code(cells[0]) and len([c for c in cells[1:] if c]) >= 2 \
                    and max((len(c) for c in cells[1:]), default=0) > 60:
                return True
        return False

    def _course_table(self, rows: list[list[str]], pno: int) -> None:
        for r in rows:
            cells = [clean(c) for c in r]
            ci = next((i for i, c in enumerate(cells[:3]) if is_code(c)), None)
            if ci is None and self._pending_row(cells, pno):
                continue
            if ci is None:
                rest = [c for c in cells if c]
                if not rest or re.match(r"^(courses?\s*(id|code|no)|credits?|content|course title|l-t-p)", rest[0], re.I):
                    continue
                if self.courses:  # syllabus spilling over from the row above or the previous page
                    self._append_content(" ".join(rest), pno)
                continue
            ji = next((j for j in range(ci + 1, len(cells)) if CRED_RX.search(cells[j])
                       and len(cells[j]) <= 24), None)
            title = " ".join(c for c in cells[ci + 1:ji] if c) if ji else ""
            after = [c for c in cells[(ji + 1 if ji is not None else ci + 1):] if c]
            content = max(after, key=len) if after else ""
            code = norm_code(cells[ci])
            credits = parse_credits(cells[ji]) if ji is not None else None
            last = self.courses[-1] if self.courses else None
            stitching = last is not None and ji is None and (last["code"] == code or last["code"] is None)
            if not title and ji is None and after and not stitching and len(after) > 1 and len(after[0]) <= 120:
                title, content = after[0], max(after[1:], key=len)
            if last is not None and (last["code"] == code or (last["code"] is None and not title and credits is None)):
                # A row split by a page break: the vertically centred code landed on both pages (same code), or
                # the title and credits sit on the previous page with the code on this one (pending row).
                if last["code"] is None:
                    last["code"], last["code_raw"] = code, cells[ci]
                if title and not last["title"]:
                    last["title"] = title.rstrip(" .")
                if credits and not last["credits"]:
                    last["credits"] = credits.as_dict()
                self._append_content(content, pno)
                continue
            self.courses.append({"code": code, "code_raw": cells[ci], "dept": self.dept,
                                 "title": title.rstrip(" ."), "credits": credits.as_dict() if credits else None,
                                 "_content": content, "source": {"file": self.src, "page": pno},
                                 "catalogue_year": self.year})

    def _pending_row(self, cells: list[str], pno: int) -> bool:
        """Title + credits without a code: the code is on the next page. Keep the row until it arrives."""
        ji = next((j for j, c in enumerate(cells) if CRED_RX.search(c) and len(c) <= 24), None)
        if ji is None or ji == 0:
            return False
        title = " ".join(c for c in cells[:ji] if c)
        if not title or len(title) > 120:
            return False
        after = [c for c in cells[ji + 1:] if c]
        cr = parse_credits(cells[ji])
        # The code can sit inside the title cell: "AE209 / ESO209A DYNAMICS", "AE699. M TECH THESIS"
        lead = re.match(rf"^(?:(?:DC|DE|OE)\s*[-–]\s*)?((?:{CODE_TOKEN})(?:\s*[/,]\s*(?:{CODE_TOKEN}))*)[.:\s]+(.+)$", title)
        code, also = None, []
        if lead:
            codes = [norm_code(c) for c in re.split(r"\s*[/,]\s*", lead.group(1))]
            code, also, title = codes[0], codes[1:], lead.group(2)
        self.courses.append({"code": code, "code_raw": lead.group(1) if lead else "", "dept": self.dept,
                             **({"cross_listed": also} if also else {}), "title": title.rstrip(" ."),
                             "credits": cr.as_dict() if cr else None, "_content": max(after, key=len) if after else "",
                             "source": {"file": self.src, "page": pno}, "catalogue_year": self.year})
        return True

    def _append_content(self, text: str, pno: int) -> None:
        last = self.courses[-1]
        last["_content"] = (last["_content"] + " " + text).strip()
        pages = last["source"].setdefault("pages", [last["source"]["page"]])
        if pno not in pages:
            pages.append(pno)

    def _template_table(self, rows: list[list[str]], pno: int, title: str) -> None:
        cells0 = [clean(c) for c in rows[0]]
        if not title or not re.search(r"template|program|minor|major|degree", title, re.I):
            lead = next((c for c in cells0 if c and not SEM_HEADER.match(c)), "")
            title = lead if re.search(r"template|program|minor|major|degree", lead, re.I) else (title or lead)
        lead_row = " ".join(c for c in cells0 if c)
        ptype = programme_type(title)
        if ptype in ("OTHER", "DD") and re.search(r"template|program|degree|minor|major", lead_row, re.I):
            ptype = programme_type(lead_row) if programme_type(lead_row) != "OTHER" else ptype
            title = lead_row if ptype != "OTHER" else title
        t = {"id": "", "dept": self.dept, "title": title, "programme_type": ptype,
             "columns": [], "semesters": {}, "totals": {}, "notes": [], "source": {"file": self.src, "pages": [pno]},
             "catalogue_year": self.year, "_open": True}
        self.templates.append(t)
        self._template_rows(t, rows, pno)

    def _template_rows(self, t: dict[str, Any], rows: list[list[str]], pno: int) -> None:
        if pno not in t["source"]["pages"]:
            t["source"]["pages"].append(pno)
        for r in rows:
            cells = [clean(c) for c in r]
            filled = [c for c in cells if c]
            if not filled:
                continue
            headers = [bool(SEM_HEADER.match(c)) for c in cells]
            if sum(headers) >= 2 or (not t["columns"] and any(headers)):
                if not t["columns"]:
                    t["columns"] = cells
                    continue
                # second header row (e.g. "Odd Sem | Even Sem" under "UG Pre-requisites"): fill empty labels only
                t["columns"] += [""] * (len(cells) - len(t["columns"]))
                for i, c in enumerate(cells):
                    if headers[i] and not SEM_HEADER.match(t["columns"][i] or ""):
                        t["columns"][i] = c
                cells = [c if not headers[i] else "" for i, c in enumerate(cells)]
                filled = [c for c in cells if c]
                if not filled:
                    continue
            if len(filled) == 1 and len(filled[0]) > 25 and not (CODE_WITH_CREDITS.search(filled[0])
                                                                 or SLOT_WITH_CREDITS.search(filled[0])):
                if filled[0] != t["title"]:
                    t["notes"].append(filled[0])
                continue
            if all(TOTAL_CELL.match(c) for c in filled) and t["columns"]:
                for col, c in zip(t["columns"], cells):
                    if c and col:
                        t["totals"][col] = c
                continue
            for i, c in enumerate(cells):
                if not c:
                    continue
                col = t["columns"][i] if i < len(t["columns"]) and t["columns"][i] else f"col{i + 1}"
                t["semesters"].setdefault(col, []).extend(parse_template_cell(c))

    def _credit_table(self, rows: list[list[str]], pno: int, title: str) -> None:
        out = []
        for r in rows:
            cells = [clean(c) for c in r]
            if not any(cells):
                continue
            garbled = any(GARBLED.search(c) for c in cells)
            out.append({"cells": cells, **({"garbled_text": True} if garbled else {})})
        self.credit_tables.append({"dept": self.dept, "title": title, "rows": out,
                                   "source": {"file": self.src, "page": pno}, "catalogue_year": self.year})
        if any(r.get("garbled_text") for r in out):
            self.issues.add("WARN", "credit_table_text", f"{self.dept}: overlapping text in a credit table on page "
                            f"{pno}; raw cells kept, values need a manual read", f"{self.src}#p{pno}")

    def _page_facts(self, text: str, pno: int) -> None:
        for prog, value in CPI_RX.findall(text):
            self.cpi_criteria.append({"dept": self.dept, "programme": prog.upper().strip("."), "min_cpi": float(value),
                                      "comparison": "above" if re.search(rf"{prog}\s*:?\s*above", text, re.I) else ">=",
                                      "source": {"file": self.src, "page": pno}, "catalogue_year": self.year})
        for name, body in MINOR_RX.findall(text):
            rule = clean(body)
            codes = sorted({norm_code(c) for c in re.findall(r"\b[A-Za-z]{2,5}\s?\d{3}[A-Za-z]{0,2}\b", rule)})
            if codes and re.search(r"complete|any|courses|following", rule, re.I):
                self.minors.append({"dept": self.dept, "name": clean(name), "rule_text": rule[:600], "courses": codes,
                                    "source": {"file": self.src, "page": pno}, "catalogue_year": self.year})

    # ------------------------------------------------------------------ finish
    def _finish(self) -> None:
        for c in [c for c in self.courses if c["code"] is None]:
            self.issues.add("WARN", "course_without_code", f"{self.dept}: row {c['title']!r} never received a code",
                            f"{self.src}#p{c['source']['page']}")
        self.courses = [c for c in self.courses if c["code"] is not None]
        for c in self.courses:
            if c["credits"] is None:
                self.issues.add("WARN", "credits_missing", f"{c['code']}: no L-T-P-D-C credits in the catalogue row",
                                f"{self.src}#p{c['source']['page']}")
        for t in self.templates:
            t.pop("_open", None)
        by_type: dict[str, int] = {}
        for t in self.templates:
            n = by_type[t["programme_type"]] = by_type.get(t["programme_type"], 0) + 1
            t["id"] = f"{self.dept}:{t['programme_type']}" + (f":{n}" if n > 1 else "")
        merged: dict[str, dict[str, Any]] = {}
        for c in self.courses:
            body, refs = split_content(c.pop("_content"))
            c["content"] = body
            c["references"] = refs
            c["topics"] = split_topics(body)
            c["prerequisites"] = prerequisites(body + " " + refs)
            prev = merged.get(c["code"])
            if prev is None:
                merged[c["code"]] = c
            else:
                self.issues.add("INFO", "duplicate_course_row", f"{c['code']} listed twice in {self.dept}; kept the "
                                f"longer entry", f"{self.src}#p{c['source']['page']}")
                if len(c["content"]) > len(prev["content"]):
                    merged[c["code"]] = c
        self.courses = list(merged.values())

    def result(self) -> dict[str, Any]:
        return {"dept": self.dept, "dept_name": self.dept_name, "catalogue_year": self.year, "file": self.src,
                "courses": self.courses, "templates": self.templates, "credit_tables": self.credit_tables,
                "cpi_criteria": self.cpi_criteria, "minors": self.minors}


def parse_catalogue(path: Path, dept: str, year: str, issues: Optional[Issues] = None) -> dict[str, Any]:
    return CatalogueParser(path, dept, year, issues or Issues()).parse().result()
