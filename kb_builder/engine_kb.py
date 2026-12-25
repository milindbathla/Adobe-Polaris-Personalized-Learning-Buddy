"""Engine KB for one programme, built from the ingested catalogue and the programme template (CLAUDE.md 9.1:
promoting catalogue rows into the engine KB is an ingestion step, not a hand edit).

    python -m kb_builder.engine_kb            # writes data/kb/engine/che_bt/kb/{structure,competency,content,rules}.json

The placeholder engine KB (recommendation_system/data/kb) uses invented 4-credit courses whose codes clash with
real ones (its CHE213 is "Fluid Mechanics"; the catalogue's CHE213 is "Mass Transfer and Separation Processes")
and no template, so the rulebook's template, compulsory and load rules report NOT_EVALUATED. This build uses:

  * every course of the B.Tech ChE template (data/kb/catalogue/programmes_2026.json, CHE:BT) with its template
    semester and template credits, flagged compulsory; institute-core courses the catalogue does not describe get
    a neutral title ("Institute core MTH111") instead of an invented one;
  * scheme slots (ELC, EME) as one template course each, HSS slots as a pool of real HSS courses, and the DE/OE
    slots as pools of real catalogue electives (earliest semester 5, as the template note says);
  * the placeholder KB's skills, topics, resources and practice items, with each topic moved to the real course
    that teaches it (table TOPIC_COURSE below), plus a Research / Masters goal profile.

Prerequisites: the catalogue lists almost none. The few added for electives are marked
``prereq_source: "inferred"`` so the data-quality page can show them as unverified.
"""
from __future__ import annotations

import json
import re
from copy import deepcopy
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CATALOGUE = ROOT / "data" / "kb" / "catalogue"
OFFERINGS = ROOT / "data" / "kb" / "offerings"
PLACEHOLDER = ROOT / "recommendation_system" / "data" / "kb"
OUT = ROOT / "data" / "kb" / "engine" / "che_bt"
TEMPLATE_ID = "CHE:BT"

# institute core / engineering science: category per course code prefix
CATEGORY = {"ESO": "ESO"}
IC_PREFIXES = ("MTH1", "PHY1", "CHM1", "TA1", "PE1", "ETH1", "ESC", "LIF1")

# electives: (code, type, earliest semester, inferred prerequisite or None)
DE_POOL = [("CHE642A", None), ("CHE648", "CHE311"), ("CHE652", None), ("CHE657", "CHE655A"),
           ("CHE611", "CHE311"), ("CHE631A", "CHE331"), ("CHE627", None), ("CHE677A", None),
           ("CHE673", None), ("CHE454A", None)]
DC_ALT = ["CHE655A", "CHE668A"]  # template semester 6: CHE655 (12) / CHE668 (9)
OE_POOL = [("MTH409", "ESC111"), ("CS345", "MTH409"), ("CS253", "ESC111"), ("CS330", "MTH409"),
           ("CS315", "MTH409"), ("CS365", "MTH409"), ("MSO201", None), ("MTH201", None), ("MTH308", None),
           ("ECO271", None)]
HSS_POOL = ["PSY151", "ECO111", "ECO211", "ENG122", "ENG123", "PSY152"]

# placeholder topic -> the real course that teaches it
TOPIC_COURSE = {
    "t_calculus": "MTH111", "t_che_intro": "CHE251", "t_thermo_laws": "CHE221", "t_vle": "CHE221",
    "t_conduction": "CHE212", "t_bernoulli": "CHE311", "t_pipe_flow": "CHE311", "t_numerical_odes": "CHE642A",
    "t_mccabe_thiele": "CHE213", "t_absorption": "CHE213", "t_kinetics": "CHE331", "t_diffusion": "CHE213",
    "t_pid": "CHE381", "t_transport": "CHE311", "t_flowsheet": "CHE352", "t_hazop": "CHE453", "t_npv": "CHE352",
    "t_polymers": "CHE677A", "t_refining": "CHE261", "t_bioreactors": "CHE668A", "t_cfd": "CHE648",
    "t_lp": "CHE652", "t_ml_che": "CHE655A", "t_arrays": "MTH409", "t_binary_trees": "MTH409",
    "t_graph_algos": "CS345", "t_dp": "CS345", "t_html_js": "CS253", "t_system_design_basics": "CS253",
    "t_micro_econ": "ECO211", "t_cognition": "PSY151", "t_probability": "MSO201", "t_matrices": "MTH201",
}
NEW_SKILLS = [{"id": "sk_research_methods", "name": "Research Methods & Technical Writing", "kind": "SOFT",
               "levels": 4}]
NEW_TOPICS = [
    {"id": "t_intro_programming", "course_code": "ESC111", "title": "Programming Fundamentals (Python)", "study_hours": 12.0, "prep_hours": 4.8,
     "teaches": [{"skill_id": "sk_programming", "target_level": 2, "weight": 1.0}], "intro": True},
    {"id": "t_linear_algebra_1", "course_code": "MTH113", "title": "Linear Algebra and Differential Equations", "study_hours": 12.0, "prep_hours": 4.8,
     "teaches": [{"skill_id": "sk_eng_math", "target_level": 2, "weight": 1.0},
                 {"skill_id": "sk_linear_algebra", "target_level": 2, "weight": 0.5}]},
    {"id": "t_reactor_adv", "course_code": "CHE631A", "title": "Non-ideal Reactors and Catalysis", "study_hours": 24.0, "prep_hours": 9.6,
     "teaches": [{"skill_id": "sk_reaction_eng", "target_level": 4, "weight": 1.0}], "prereq_topics": ["t_kinetics"]},
    {"id": "t_transport_adv", "course_code": "CHE611", "title": "Advanced Transport Phenomena", "study_hours": 24.0, "prep_hours": 9.6,
     "teaches": [{"skill_id": "sk_fluid_mech", "target_level": 4, "weight": 1.0},
                 {"skill_id": "sk_heat_transfer", "target_level": 4, "weight": 0.5}], "prereq_topics": ["t_transport"]},
    {"id": "t_os", "course_code": "CS330", "title": "Processes, Memory and Concurrency", "study_hours": 18.0, "prep_hours": 7.2,
     "teaches": [{"skill_id": "sk_system_design", "target_level": 3, "weight": 1.0}]},
    {"id": "t_ml_models", "course_code": "CHE657", "title": "Supervised Learning for Process Data", "study_hours": 18.0, "prep_hours": 7.2,
     "teaches": [{"skill_id": "sk_data_science", "target_level": 3, "weight": 1.0}], "prereq_topics": ["t_ml_che"]},
    {"id": "t_research_methods", "course_code": None, "title": "Reading Papers, Experiment Design and Writing", "study_hours": 18.0, "prep_hours": 7.2,
     "teaches": [{"skill_id": "sk_research_methods", "target_level": 3, "weight": 1.0}], "intro": True},
]
NEW_RESOURCES = [
    {"id": "vid_python_basics", "title": "Python for Engineers: First Programs", "provider": "Open courseware",
     "format": "VIDEO", "duration_min": 30, "difficulty": 1, "quality": 0.8, "intro": True,
     "covers": [{"topic_id": "t_intro_programming", "depth": 1.0}]},
    {"id": "reading_research_methods", "title": "How to Read a Research Paper (and Write One)",
     "provider": "Open resource", "format": "READING", "duration_min": 45, "difficulty": 2, "quality": 0.8,
     "covers": [{"topic_id": "t_research_methods", "depth": 1.0}]},
    {"id": "vid_os_concepts", "title": "Operating Systems Concepts", "provider": "Open courseware", "format": "VIDEO",
     "duration_min": 40, "difficulty": 3, "quality": 0.75, "covers": [{"topic_id": "t_os", "depth": 1.0}]},
    {"id": "vid_catalysis", "title": "Catalysis and Non-ideal Reactors", "provider": "Open courseware",
     "format": "VIDEO", "duration_min": 40, "difficulty": 3, "quality": 0.75,
     "covers": [{"topic_id": "t_reactor_adv", "depth": 1.0}]},
    {"id": "reading_transport_adv", "title": "Transport Phenomena: Worked Derivations", "provider": "Open resource",
     "format": "READING", "duration_min": 50, "difficulty": 4, "quality": 0.8,
     "covers": [{"topic_id": "t_transport_adv", "depth": 1.0}]},
]
NEW_ITEMS = [
    {"id": "itm_python_exercises", "title": "Python warm-up exercises", "type": "CODE", "difficulty": 1,
     "time_limit_s": 1800, "quality": 0.75, "topic_ids": ["t_intro_programming"], "skills_evaluated": ["sk_programming"]},
    {"id": "itm_research_summary", "title": "Summarise one ChE paper in 300 words", "type": "PROBLEM_SET",
     "difficulty": 2, "time_limit_s": 2700, "quality": 0.7, "topic_ids": ["t_research_methods"],
     "skills_evaluated": ["sk_research_methods"]},
    {"id": "itm_reactor_problems", "title": "Non-ideal reactor problem set", "type": "PROBLEM_SET", "difficulty": 4,
     "time_limit_s": 2700, "quality": 0.75, "topic_ids": ["t_reactor_adv"], "skills_evaluated": ["sk_reaction_eng"]},
]
RESEARCH_GOAL = {
    "id": "g_research_masters", "name": "Research / Masters (Chemical Engineering)",
    "tags": ["research", "masters", "higher_studies", "gate", "core_che"],
    "requirements": [
        {"skill_id": "sk_fluid_mech", "target_level": 3, "essential": True},
        {"skill_id": "sk_thermo", "target_level": 3, "essential": True},
        {"skill_id": "sk_reaction_eng", "target_level": 3, "essential": True},
        {"skill_id": "sk_numerical", "target_level": 3, "essential": True},
        {"skill_id": "sk_research_methods", "target_level": 3, "essential": True},
        {"skill_id": "sk_eng_math", "target_level": 3, "essential": False},
        {"skill_id": "sk_mass_transfer", "target_level": 3, "essential": False},
        {"skill_id": "sk_heat_transfer", "target_level": 3, "essential": False},
        {"skill_id": "sk_optimization", "target_level": 2, "essential": False},
        {"skill_id": "sk_cfd", "target_level": 2, "essential": False}]}
OPPORTUNITIES = [  # synthetic dates across the four years; kinds and tags drive goal matching
    {"id": "opp_hackathon_2028", "title": "Campus Coding Hackathon", "kind": "HACKATHON", "date": "2028-02-26",
     "tags": ["software", "coding"], "duration_min": 45, "skills": ["sk_dsa"]},
    {"id": "opp_intern_season_2028", "title": "On-campus Internship Season", "kind": "PLACEMENT",
     "date": "2028-08-20", "tags": ["placement", "software"], "duration_min": 60, "skills": ["sk_dsa", "sk_algorithms"]},
    {"id": "opp_research_intern_2029", "title": "Summer Undergraduate Research Programme: applications close",
     "kind": "RESEARCH", "date": "2029-01-31", "tags": ["research", "masters"], "duration_min": 60,
     "skills": ["sk_research_methods"]},
    {"id": "opp_gate_2030", "title": "GATE 2030 Registration", "kind": "EXAM", "date": "2029-09-28",
     "tags": ["gate", "masters"], "duration_min": 30, "skills": ["sk_thermo", "sk_reaction_eng"]},
    {"id": "opp_ms_applications_2029", "title": "MS / PhD application deadlines (first round)", "kind": "EXAM",
     "date": "2029-12-01", "tags": ["masters", "research", "higher_studies"], "duration_min": 60,
     "skills": ["sk_research_methods"]},
    {"id": "opp_placement_2029", "title": "Final Placement Season", "kind": "PLACEMENT", "date": "2029-12-01",
     "tags": ["placement", "software"], "duration_min": 30, "skills": ["sk_dsa", "sk_algorithms"]},
]


def _num(s: Any) -> int:
    m = re.match(r"\s*(\d+)", str(s or ""))
    return int(m.group(1)) if m else 0


def _cat_credits(c: dict[str, Any]) -> int:
    cr = c.get("credits")
    return int((cr.get("C") if isinstance(cr, dict) else cr) or 0)


def _title(c: dict[str, Any]) -> str:
    t = re.sub(r"\s+", " ", c.get("title") or "").strip()
    return t.title() if t.isupper() else t


def _slots(offering_files: list[Path]) -> dict[str, str]:
    out: dict[str, str] = {}
    for f in offering_files:
        for o in json.loads(f.read_text(encoding="utf-8"))["offerings"]:
            if o.get("slot") and o["code"] not in out:
                out[o["code"]] = str(o["slot"])
    return out


def build() -> dict[str, Any]:
    cat = {c["code"]: c for c in json.loads((CATALOGUE / "courses_2026.json").read_text(encoding="utf-8"))["courses"]}
    progs = json.loads((CATALOGUE / "programmes_2026.json").read_text(encoding="utf-8"))
    tpl = next(t for t in progs["templates"] if t["id"] == TEMPLATE_ID)
    report: list[str] = []
    courses: list[dict[str, Any]] = []

    def course(code: str, ctype: str, credits: int, sem: int, offered: list[str], **extra: Any) -> dict[str, Any]:
        c = cat.get(code)
        title = _title(c) if c else None
        if not title:
            title = f"Institute core {code}" if ctype == "IC" else f"{code}"
            report.append(f"{code}: not in the 2026 catalogue; neutral title used")
        row = {"code": code, "title": title, "dept": (c or {}).get("dept", re.sub(r"\d.*", "", code)),
               "credits": credits, "type": ctype, "offered_in": offered, "prereq_expr": None, "anti_req": [],
               "timetable_slot": None}
        if sem:
            row.update(compulsory=ctype not in ("DE", "OE", "HSS", "DC_ALT"), template_semester=sem)
        row.update(extra)
        if c:
            row["source"] = c.get("source")
            row["catalogue_year"] = c.get("catalogue_year")
        return row

    slot_credits: dict[str, int] = {}
    schedule: dict[str, dict[str, int]] = {}  # elective slot type -> {semester: how many courses}
    for label, entries in tpl["semesters"].items():
        sem = int(re.search(r"\d+", label).group())
        parity = ["ODD"] if sem % 2 else ["EVEN"]
        for e in entries:
            kind = e["kind"]
            if kind == "COURSE":
                code = e["code"]
                ctype = "DC" if code.startswith("CHE") else CATEGORY.get(code[:3], "IC")
                if ctype == "IC" and not code.startswith(IC_PREFIXES):
                    report.append(f"{code}: institute-core prefix not recognised; kept as IC")
                courses.append(course(code, ctype, _num(e["credits"]), sem, parity))
                slot_credits[ctype] = slot_credits.get(ctype, 0) + _num(e["credits"])
            elif kind == "SCHEME" and e.get("scheme") in (1, 3):  # ELC (sem 1) and EME (sem 4): one course each
                code = "ELC111" if e["scheme"] == 1 else "EME201"
                title = "Scheme-1 course (ELC111 / ELC112 / ELC113)" if e["scheme"] == 1 else "Scheme-3 course (EME)"
                courses.append(course(code, "SCHEME", _num(e["credits"]), sem, parity, title=title))
                slot_credits["SCHEME"] = slot_credits.get("SCHEME", 0) + _num(e["credits"])
            elif kind == "SLOT" or (kind == "SCHEME" and e.get("scheme") in (2, 4, 5, 6)):
                st = "HSS" if (e.get("slot_type") == "HSS" or kind == "SCHEME") else e.get("slot_type")
                if st == "HSS" and kind == "SLOT" and any(x["kind"] == "SCHEME" for x in entries):
                    continue  # the template lists HSS-I / HSS-II both as a SLOT and as its SCHEME row
                slot_credits[st] = slot_credits.get(st, 0) + _num(e.get("credits") or 9)
                schedule.setdefault(st, {})[str(sem)] = schedule.get(st, {}).get(str(sem), 0) + 1
            elif kind == "ALTERNATIVE":
                slot_credits["DC_ALT"] = 9
                schedule.setdefault("DC_ALT", {})[str(sem)] = 1
    for code in DC_ALT:
        courses.append(course(code, "DC_ALT", _cat_credits(cat[code]), 0, ["EVEN"], earliest_semester=6))
    for code, pre in DE_POOL:
        row = course(code, "DE", _cat_credits(cat[code]), 0, ["ODD", "EVEN"], earliest_semester=5)
        if pre:
            row.update(prereq_expr=pre, prereq_source="inferred")
        courses.append(row)
    for code, pre in OE_POOL:
        row = course(code, "OE", _cat_credits(cat[code]), 0, ["ODD", "EVEN"], earliest_semester=5)
        if pre:
            row.update(prereq_expr=pre, prereq_source="inferred")
        courses.append(row)
    for code in HSS_POOL:
        courses.append(course(code, "HSS", _cat_credits(cat[code]), 0, ["ODD", "EVEN"], earliest_semester=3))
    slots = _slots(sorted(OFFERINGS.glob("offerings_*.json")))
    for c in courses:
        if c["code"] in slots and c.get("compulsory"):
            c["timetable_slot"] = None  # 2026-27 slot letters do not hold for later years; template courses never clash
    total = sum(slot_credits.values())
    programme = {"id": "BTECH_CHE", "name": "B.Tech in Chemical Engineering", "total_credits_required": total,
                 "duration_terms": 8, "template_id": TEMPLATE_ID,
                 "slots": [{"id": f"slot_{k.lower()}", "type": k, "credits": v} for k, v in sorted(slot_credits.items())],
                 "slot_schedule": schedule,
                 "notes": tpl.get("notes")}

    comp = json.loads((PLACEHOLDER / "competency.json").read_text(encoding="utf-8"))
    comp = deepcopy(comp)
    comp["skills"] += NEW_SKILLS
    codes = {c["code"] for c in courses}
    for t in comp["topics"]:
        new = TOPIC_COURSE.get(t["id"])
        if new is None:
            report.append(f"topic {t['id']}: no real course mapped; kept without a course")
        t["course_code"] = new if new in codes else None
    comp["topics"] += NEW_TOPICS
    comp["goal_profiles"] = [g for g in comp["goal_profiles"] if g["id"] != RESEARCH_GOAL["id"]] + [RESEARCH_GOAL]

    content = deepcopy(json.loads((PLACEHOLDER / "content.json").read_text(encoding="utf-8")))
    content["resources"] += NEW_RESOURCES
    content["practice_items"] += NEW_ITEMS
    content["opportunities"] = OPPORTUNITIES

    rules = deepcopy(json.loads((PLACEHOLDER / "rules.json").read_text(encoding="utf-8")))
    rules["max_credits_per_term"] = 65  # UG manual 6.1.5 (real credits now: factor 1.0)
    rules["min_credits_per_term"] = 35  # UG manual 6.1.5 minimum load (the solver keeps it soft)
    rules["open_course_default_credits"] = 3
    rules["rulebook"] = {"enabled": True, "credit_unit_factor": 1.0,
                         "capabilities": ["complete_registration", "compulsory_list", "templates"],
                         "max_repair_iterations": 3,
                         "_note": "Built by kb_builder.engine_kb from the CHE:BT template: every registration is "
                                  "in the KB with real credits, compulsory flags and template semesters."}
    return {"structure": {"programme": programme, "courses": courses}, "competency": comp, "content": content,
            "rules": rules, "report": report}


def write(out: Path = OUT) -> dict[str, Any]:
    kb = build()
    d = out / "kb"
    d.mkdir(parents=True, exist_ok=True)
    for name in ("structure", "competency", "content", "rules"):
        (d / f"{name}.json").write_text(json.dumps(kb[name], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "build_report.json").write_text(json.dumps({"template": TEMPLATE_ID, "notes": kb["report"]}, indent=2)
                                           + "\n", encoding="utf-8")
    return kb


if __name__ == "__main__":
    kb = write()
    p = kb["structure"]["programme"]
    print(f"{p['id']}: {len(kb['structure']['courses'])} courses, {p['total_credits_required']} credits, slots "
          + ", ".join(f"{s['type']}={s['credits']}" for s in p["slots"]))
    print(f"{len(kb['report'])} notes in build_report.json")
