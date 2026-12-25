"""Build data/kb/ from data/Courses of Study/ (re-runnable: add PDFs, run again).

Source discovery is by folder content, not hard-coded names:
  *-CoS<yy>.pdf          Courses of Study, catalogue year 20<yy>; the newest year is CURRENT_CATALOGUE
  Course_Schedule_*.pdf  one term of offerings
  Calendar-*.pdf         DOAA academic calendar
  *Senate-Decisions*.pdf dated change log
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

import pdfplumber

from . import __version__
from .academic_calendar import parse_calendar
from .catalogue import parse_catalogue
from .common import Issues, rejoin_split_words, sha256, vocabulary
from .schedule import parse_schedule
from .senate import parse_senate

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "data" / "Courses of Study"
OUT = ROOT / "data" / "kb"
TEXT_CODE = re.compile(r"^\s{0,20}([A-Z][A-Za-z]{1,4}\s?-?\d{3}[A-Z]?)\s{2,}", re.M)


def write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    tmp.replace(path)


def text_codes(path: Path) -> set[str]:
    """Independent count for coverage: codes at the start of a line in the plain text."""
    with pdfplumber.open(path) as pdf:
        txt = "\n".join(p.extract_text(layout=True) or "" for p in pdf.pages)
    return {re.sub(r"[\s-]", "", c).upper() for c in TEXT_CODE.findall(txt)}


def build(source: Path = SOURCE, out: Path = OUT, coverage: bool = True, log=print) -> dict[str, Any]:
    issues = Issues()
    files = sorted(p for p in source.rglob("*.pdf"))
    manifest = {"built_at": datetime.now().astimezone().isoformat(timespec="seconds"), "builder_version": __version__,
                "source_root": str(source.relative_to(ROOT)), "sources": [], "outputs": {}}
    for f in files:
        manifest["sources"].append({"file": str(f.relative_to(source)), "sha256": sha256(f), "bytes": f.stat().st_size})

    # ---------------------------------------------------------------- catalogues
    cat_files: dict[str, list[Path]] = defaultdict(list)
    for f in files:
        m = re.search(r"^([A-Z]+)-CoS(\d{2})\.pdf$", f.name)
        if m:
            cat_files["20" + m.group(2)].append(f)
    years = sorted(cat_files)
    current = years[-1] if years else None
    catalogues: dict[str, dict[str, Any]] = {}
    coverage_rows = []
    for year in years:
        courses, templates, credit_tables, cpi, minors, depts = [], [], [], [], [], {}
        for f in sorted(cat_files[year]):
            dept = f.name.split("-")[0]
            log(f"  catalogue {year} {dept}")
            r = parse_catalogue(f, dept, year, issues)
            depts[dept] = {"name": r["dept_name"], "file": r["file"], "courses": len(r["courses"]),
                           "templates": len(r["templates"])}
            courses += r["courses"]
            templates += r["templates"]
            credit_tables += r["credit_tables"]
            cpi += r["cpi_criteria"]
            minors += r["minors"]
            if coverage and year == current:
                expected = text_codes(f)
                got = {c["code"] for c in r["courses"]}
                missing = sorted(expected - got)
                coverage_rows.append({"dept": dept, "parsed": len(got), "text_scan": len(expected),
                                      "missing_vs_text_scan": missing[:30], "n_missing": len(missing)})
                if missing:
                    issues.add("WARN", "coverage", f"{dept} {year}: {len(missing)} code(s) seen in the text but not "
                               f"parsed as course rows: {', '.join(missing[:10])}", r["file"])
        # one row per code across departments (cross-listed codes keep the first department's row)
        by_code: dict[str, dict[str, Any]] = {}
        for c in courses:
            if c["code"] in by_code:
                prev = by_code[c["code"]]
                prev.setdefault("also_listed_in", []).append(c["dept"])
                if len(c["content"]) > len(prev["content"]):
                    c["also_listed_in"] = prev.get("also_listed_in", []) + [prev["dept"]]
                    by_code[c["code"]] = c
                continue
            by_code[c["code"]] = c
        # words the PDF text layer split in two ("Opera tions"), checked against this catalogue's own syllabi
        vocab = vocabulary(c.get("content") if isinstance(c.get("content"), str) else " ".join(c.get("content") or [])
                           for c in by_code.values())
        repaired = 0
        for c in by_code.values():
            fixed = rejoin_split_words(c["title"], vocab)
            if fixed != c["title"]:
                c["title_raw"], c["title"] = c["title"], fixed
                repaired += 1
        if repaired:
            issues.add("INFO", "titles", f"{year}: {repaired} course title(s) had a word split by the PDF text layer "
                       "and were rejoined (the printed form is kept as title_raw)", "catalogue")
        catalogues[year] = {"courses": by_code, "templates": templates, "credit_tables": credit_tables,
                            "cpi_criteria": cpi, "minors": minors, "departments": depts}
        if year != current:  # the current catalogue is written after offerings fill its missing credits
            write(out / "catalogue" / f"courses_{year}.json",
                  {"catalogue_year": year, "status": "PREVIOUS", "count": len(by_code),
                   "courses": sorted(by_code.values(), key=lambda c: c["code"])})
        write(out / "catalogue" / f"programmes_{year}.json",
              {"catalogue_year": year, "departments": depts, "templates": templates, "credit_tables": credit_tables,
               "cpi_criteria": cpi, "minors": minors,
               "_note": "Templates as printed. Credit tables flagged garbled_text need a manual read. Skills and "
                        "UG-manual rules (credit limits, minor cut-offs) are not part of this data yet."})

    # ---------------------------------------------------------------- catalogue diff
    if len(years) >= 2:
        a, b = catalogues[years[-2]]["courses"], catalogues[years[-1]]["courses"]
        changed = []
        for code in sorted(set(a) & set(b)):
            diffs = {}
            if a[code]["title"].lower() != b[code]["title"].lower():
                diffs["title"] = [a[code]["title"], b[code]["title"]]
            ca, cb = (a[code].get("credits") or {}).get("C"), (b[code].get("credits") or {}).get("C")
            if ca != cb:
                diffs["credits"] = [ca, cb]
            if diffs:
                changed.append({"code": code, **diffs})
        write(out / "catalogue" / f"course_changes_{years[-2]}_{years[-1]}.json",
              {"from": years[-2], "to": years[-1], "added": sorted(set(b) - set(a)), "removed": sorted(set(a) - set(b)),
               "changed": changed})

    # ---------------------------------------------------------------- offerings
    cur = catalogues.get(current, {}).get("courses", {})
    observed: dict[str, dict[str, Any]] = {}
    for f in files:
        if not f.name.startswith("Course_Schedule"):
            continue
        log(f"  schedule {f.name}")
        s = parse_schedule(f, issues)
        if not s.get("term"):
            continue
        for o in s["offerings"]:
            match = o["code"] if o["code"] in cur else next(
                (c for c in (o["code"] + "A", o["code"].rstrip("A"), o["code"][:-1]) if c in cur and c != o["code"]),
                None)
            o["catalogue_code"] = match
            if match is None:
                issues.add("INFO", "offering_not_in_catalogue", f"{o['code']} ({o['term']}) not in the {current} "
                           "catalogue (not yet added to Courses of Study, or a code variant)", o["source"]["file"])
            elif match != o["code"]:
                o["code_match"] = "variant"
            cc = (cur.get(match or "", {}).get("credits") or {}).get("C")
            oc = (o.get("credits") or {}).get("C")
            if match and cc is not None and oc is not None and cc != oc:
                issues.add("WARN", "credit_mismatch", f"{o['code']}: catalogue {cc} credits, schedule {oc} ({o['term']})",
                           o["source"]["file"])
            if match and not cur[match].get("credits") and o.get("credits"):
                # The catalogue row has no credits (CSE prints none); take them from the schedule, with provenance.
                cur[match]["credits"] = {**o["credits"], "source": f"schedule {o['term']}"}
            ob = observed.setdefault(match or o["code"], {"code": match or o["code"], "terms": [], "parities": set(),
                                                          "slots": set(), "types": set()})
            ob["terms"].append(o["term"])
            ob["parities"].add(o["parity"])
            if o["slot"]:
                ob["slots"].add(o["slot"])
            ob["types"] |= set(o["course_types"])
        write(out / "offerings" / f"offerings_{s['term']}.json",
              {"term": s["term"], "parity": s["parity"], "alias": s["alias"], "file": s["file"],
               "count": len(s["offerings"]), "offerings": s["offerings"],
               "_note": "Instructor names and emails are dropped at ingestion."})
    index = [{"code": v["code"], "observed_terms": sorted(set(v["terms"])), "observed_parity": sorted(v["parities"]),
              "slots": sorted(v["slots"]), "course_types": sorted(v["types"]),
              "inferred_offered_in": sorted(v["parities"]),
              "inference": "INFERRED from one academic year of schedules; not a catalogue rule"}
             for v in sorted(observed.values(), key=lambda x: x["code"])]
    write(out / "offerings" / "offering_index.json",
          {"count": len(index), "basis": "Course schedules present in the source folder", "courses": index})

    if current:
        write(out / "catalogue" / f"courses_{current}.json",
              {"catalogue_year": current, "status": "CURRENT", "count": len(cur),
               "courses": sorted(cur.values(), key=lambda c: c["code"]),
               "_note": "credits.source = 'schedule <term>' where the catalogue row printed no credits"})

    # ---------------------------------------------------------------- calendar
    cal_events, cal_terms = [], []
    for f in files:
        if f.name.lower().startswith("calendar"):
            log(f"  calendar {f.name}")
            c = parse_calendar(f, issues)
            cal_events += c["events"]
            cal_terms += [t for t in c["terms"] if t["term"] not in {x["term"] for x in cal_terms}]
    write(out / "calendar" / "academic_calendar.json",
          {"terms": cal_terms, "count": len(cal_events), "events": cal_events,
           "_note": "Events with quality_flags disagree with themselves in the source (weekday vs date, date outside "
                    "the term); the dates are kept as printed."})

    # ---------------------------------------------------------------- senate change log
    log_items = []
    for f in files:
        if "senate" in f.name.lower():
            log(f"  senate {f.name}")
            log_items += parse_senate(f, issues)["items"]
    log_items.sort(key=lambda x: (x["meeting_start"] or "", x["serial"]))
    write(out / "changelog" / "senate_decisions.json",
          {"count": len(log_items), "kind": "CHANGE_LOG", "items": log_items,
           "_note": "Titles of Senate decisions, dated by meeting. Context only: engines do not enforce these."})

    # ---------------------------------------------------------------- cross checks
    all_codes = set().union(*(set(c["courses"]) for c in catalogues.values())) if catalogues else set()
    if current:
        cc = catalogues[current]
        tmpl_missing = defaultdict(set)
        for t in cc["templates"]:
            for items in t["semesters"].values():
                for it in items:
                    codes = [it.get("code")] + [o["code"] for o in it.get("options", [])]
                    for code in filter(None, codes):
                        if code not in cc["courses"]:
                            tmpl_missing[code].add(t["id"])
        for code, tids in sorted(tmpl_missing.items()):
            issues.add("INFO", "template_course_not_in_catalogue", f"{code} used in {', '.join(sorted(tids))[:120]} "
                       "but not described in any department file (institute core / ESO courses are not in this data)")
        for c in cc["courses"].values():
            if not c["content"]:
                issues.add("WARN", "no_content", f"{c['code']}: empty syllabus", c["source"]["file"])
            for p in (c.get("prerequisites") or {}).get("codes", []):
                if p not in all_codes:
                    issues.add("INFO", "prereq_not_in_catalogue", f"{c['code']} names prerequisite {p}, which is not "
                               "in the data", c["source"]["file"])

    # ---------------------------------------------------------------- quality report
    sev = defaultdict(int)
    for i in issues.rows:
        sev[i.severity] += 1
    by_check = defaultdict(int)
    for i in issues.rows:
        by_check[f"{i.severity}:{i.check}"] += 1
    stats = {"catalogue_years": years, "current_catalogue": current,
             "courses": {y: len(c["courses"]) for y, c in catalogues.items()},
             "templates": {y: len(c["templates"]) for y, c in catalogues.items()},
             "cpi_criteria": {y: len(c["cpi_criteria"]) for y, c in catalogues.items()},
             "minors": {y: len(c["minors"]) for y, c in catalogues.items()},
             "offering_terms": sorted({t for v in observed.values() for t in v["terms"]}),
             "offerings_indexed": len(index), "calendar_events": len(cal_events), "senate_items": len(log_items),
             "courses_with_prerequisites": sum(1 for c in cur.values() if (c.get("prerequisites") or {}).get("codes")),
             "courses_with_topics": sum(1 for c in cur.values() if c["topics"]),
             "courses_with_credits": sum(1 for c in cur.values() if c.get("credits"))}
    write(out / "quality" / "quality_report.json",
          {"stats": stats, "severity_counts": dict(sev), "by_check": dict(sorted(by_check.items())),
           "coverage": coverage_rows, "issues": [i.as_dict() for i in issues.rows]})
    (out / "quality" / "quality_report.md").write_text(render_report(stats, coverage_rows, issues, by_check),
                                                        encoding="utf-8")
    manifest["outputs"] = {str(p.relative_to(out)): sha256(p) for p in sorted(out.rglob("*.json"))
                           if p.name != "manifest.json"}
    manifest["stats"] = stats
    write(out / "manifest.json", manifest)
    return {"stats": stats, "severity_counts": dict(sev)}


def render_report(stats: dict[str, Any], coverage: list[dict[str, Any]], issues: Issues,
                  by_check: dict[str, int]) -> str:
    cur = stats["current_catalogue"]
    lines = [f"# KB build quality report", "",
             f"Current catalogue: **{cur}** (previous: {', '.join(y for y in stats['catalogue_years'] if y != cur) or 'none'}). "
             f"Offering terms: {', '.join(stats['offering_terms']) or 'none'}.", "",
             "| Measure | Value |", "|---|---|"]
    for k in ("courses", "templates", "cpi_criteria", "minors"):
        lines.append(f"| {k} | {', '.join(f'{y}: {n}' for y, n in stats[k].items())} |")
    for k in ("courses_with_credits", "courses_with_topics", "courses_with_prerequisites", "offerings_indexed",
              "calendar_events", "senate_items"):
        lines.append(f"| {k} | {stats[k]} |")
    if coverage:
        lines += ["", f"## Coverage ({cur}): parsed course rows vs an independent text scan", "",
                  "| Dept | Parsed | Text scan | Missing |", "|---|---|---|---|"]
        for r in coverage:
            lines.append(f"| {r['dept']} | {r['parsed']} | {r['text_scan']} | {r['n_missing']}"
                         + (f" ({', '.join(r['missing_vs_text_scan'][:6])})" if r["n_missing"] else "") + " |")
        lines.append("")
        lines.append("A text-scan code can be a false positive (a code inside a syllabus or template cell), so "
                     "'missing' rows are leads to check, not confirmed losses.")
    lines += ["", "## Issues by check", "", "| Check | Count |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in sorted(by_check.items())]
    warn = [i for i in issues.rows if i.severity in ("ERROR", "WARN") and i.check != "coverage"]
    if warn:
        lines += ["", "## Warnings (first 60)", ""]
        lines += [f"- **{i.check}**: {i.message} ({i.source})" for i in warn[:60]]
    return "\n".join(lines) + "\n"
