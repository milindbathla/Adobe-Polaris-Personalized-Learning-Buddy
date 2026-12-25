"""Minimal .xlsx / .xlsm reader on the standard library (an Office Open XML file is a zip of XML parts).

Reads cell values only: cached formula results, shared and inline strings. No styles, no macros, no formulas
evaluated. That is all the goal-taxonomy workbooks need, and it avoids a spreadsheet dependency (see
docs/DECISIONS.md D17).
"""
from __future__ import annotations

import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
       "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
_M = "{%s}" % _NS["m"]
_REF = re.compile(r"([A-Z]+)(\d+)")


@dataclass
class Sheet:
    name: str
    rows: dict[int, dict[str, str]]  # row number -> column letter -> text value

    def table(self, first_header: str) -> list[dict[str, str]]:
        """Rows under the first header row whose column A equals ``first_header``, keyed by header text."""
        for n in sorted(self.rows):
            if self.rows[n].get("A", "").strip() == first_header:
                header = {col: v.strip() for col, v in self.rows[n].items() if v.strip()}
                out, prev = [], n
                for m in sorted(r for r in self.rows if r > n):
                    cells = self.rows[m]
                    rec = {h: cells.get(col, "").strip() for col, h in header.items()}
                    if m != prev + 1 or not any(rec.values()):
                        break  # a blank row ends the table (blank rows are absent from the sheet XML)
                    prev = m
                    rec["_row"] = str(m)
                    out.append(rec)
                return out
        return []


def _text(si: ET.Element) -> str:
    return "".join(t.text or "" for t in si.iter(_M + "t"))


def read_workbook(path: Path, only: Optional[Callable[[str], bool]] = None) -> dict[str, Sheet]:
    """Sheet name -> Sheet. ``only(name)`` limits parsing to the sheets it accepts (large audit sheets are skipped)."""
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        shared = ([_text(si) for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", _NS)]
                  if "xl/sharedStrings.xml" in names else [])
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
        out: dict[str, Sheet] = {}
        for sh in wb.find("m:sheets", _NS):
            name = sh.get("name")
            if only is not None and not only(name):
                continue
            target = rels[sh.get("{%s}id" % _NS["r"])].lstrip("/")
            part = target if target.startswith("xl/") else "xl/" + target
            rows: dict[int, dict[str, str]] = {}
            for c in ET.fromstring(z.read(part)).iter(_M + "c"):
                m = _REF.fullmatch(c.get("r", ""))
                if not m:
                    continue
                t, v = c.get("t"), c.find("m:v", _NS)
                if t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(_M + "t"))
                elif v is None or v.text is None:
                    continue
                elif t == "s":
                    val = shared[int(v.text)]
                elif t == "b":
                    val = "TRUE" if v.text == "1" else "FALSE"
                else:
                    val = v.text
                if val != "":
                    rows.setdefault(int(m.group(2)), {})[m.group(1)] = val
            out[name] = Sheet(name, rows)
    return out
