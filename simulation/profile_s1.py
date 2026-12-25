"""Student S1, exactly as the simulation brief supplies it, with the provenance of every attribute.

Labels:  supplied = stated in the brief;  derived = computed from supplied facts plus a repository source (named);
         inferred = an assumption we had to make (each says why);  unknown = not supplied, left unanswered.
Nothing here is sent anywhere except through the real onboarding flow (simulation/onboarding_driver.py).
"""
from __future__ import annotations

import re
from typing import Any, Optional

STUDENT_ID = "S1"

SUPPLIED: dict[str, Any] = {
    "student_id": "S1",
    "programme": "B.Tech BSBE (Biological Sciences and Bioengineering)",
    "year": 3,
    "semester": "5th semester, post-midsems",
    "cgpa": 8.7,
    "primary_goals": ["SDE placement (Google / Microsoft level) by the end of 7th semester",
                      "YouTube freelancing / content creation (part time)"],
    "long_term_arrangement": "full-time SDE job + part-time YouTube content creation",
    "interest": "high-action game designing",
    "youtube": "established creator, more than 200,000 subscribers",
    "game_design_experience": "creates and plays games he designs himself; current games are 'decent'",
    "internship": "offer from Skyesports to enhance their game design, summer before 7th semester",
    "sde_preparation": "has never seriously studied for SDE placements",
    "video_editing": "edits his own videos to save money; viewer feedback says the editing is poor",
    "targets": {"game_design": "mastery-level improvement within 8 months",
                "video_editing": "mastery-level improvement within 2 months",
                "sde": "placement by the end of 7th semester"},
    "weekly_hours": {"sde": 6, "creative": 13, "total": 19,
                     "note": "hard weekly limits outside academic classes"},
    "hard_exclusion": "no mathematics-related courses in recommendations or the plan",
}

# Course history: the brief says "according to the supplied CHE template ... validate against the BSBE curriculum".
# No per-student CHE record was supplied. The repository holds both templates (data/kb/catalogue/programmes_2026.json:
# "BSBE:BT" and "CHE:BT"). The student's programme is BSBE, so semesters 1-4 come from BSBE:BT. They differ from
# CHE:BT in PHY115 (sem 1), PHY112 + ESC112 (sem 2) and every departmental course (BSE vs CHE). Slot courses (EME,
# HSS-I, OE-1, HSS-II, DE-1) were not supplied and stay unknown. Grades were not supplied (only CGPA 8.7), so rows
# carry no grade: they are completed with an unknown grade, never invented.
TERMS = {1: "2024-ODD", 2: "2025-EVEN", 3: "2025-ODD", 4: "2026-EVEN", 5: "2026-ODD"}
BSBE_TEMPLATE = {
    1: ["MTH111", "MTH112", "PHY115", "PHY111", "TA111", "CHM112", "CHM113", "PE111"],
    2: ["ETH111", "MTH113", "MTH114", "PHY112", "CHM111", "ESC111", "ESC112", "LIF111", "PE112"],
    3: ["ESO206", "BSE211", "BSE221"],
    4: ["ESC201", "BSE222", "BSE223", "BSE322"],
    5: ["BSE311", "BSE312", "BSE411", "BSE412"],   # running now (5th semester)
}
CHE_TEMPLATE_DIFF = {
    1: {"BSBE": ["PHY115"], "CHE": ["PHY112"]},
    2: {"BSBE": ["PHY112", "ESC112"], "CHE": ["PHY113", "ESC113"]},
    3: {"BSBE": ["ESO206", "BSE211", "BSE221"], "CHE": ["ESC201", "ESO201", "ESO204", "CHE201", "CHE251"]},
    4: {"BSBE": ["ESC201", "BSE222", "BSE223", "BSE322"], "CHE": ["CHE212", "CHE213", "CHE221", "CHE261", "CHE200"]},
    5: {"BSBE": ["BSE311", "BSE312", "BSE411", "BSE412"], "CHE": ["CHE311", "CHE331", "CHE381"]},
}
UNKNOWN_SLOTS = ["SCHEME-1 ELC (sem 1)", "SCHEME-2 EME (sem 3)", "OE-1 (sem 3)", "SCHEME-3 HSS-I (sem 4)",
                 "HSS-II (sem 5)", "DE-1 (sem 5)"]


def manual_course_lines() -> str:
    """CODE TERM per line (no grade: not supplied). Past terms -> completed, grade unknown; 2026-ODD -> current."""
    out = []
    for sem, codes in BSBE_TEMPLATE.items():
        for c in codes:
            out.append(f"{c} {TERMS[sem]}")
    return "\n".join(out)


RESUME_TXT = """PROJECTS
Designs, builds and plays his own high-action games, shown on his YouTube channel
EXPERIENCE
YouTube content creator with more than 200,000 subscribers; plans, records and edits his own videos
Internship offer: Skyesports, game design (summer before 7th semester)
SKILLS
Game design, video editing (self-taught; viewers say editing quality needs work)
"""

PROVENANCE: list[dict[str, Any]] = [
    {"attribute": "student_id", "value": "S1", "label": "supplied"},
    {"attribute": "programme", "value": SUPPLIED["programme"], "label": "supplied"},
    {"attribute": "year / semester", "value": "3 / 5th (2026-ODD)", "label": "supplied + derived",
     "note": "term label 2026-ODD derived from the simulation date 2026-11-28 and recommendation_system/src/terms.py"},
    {"attribute": "cgpa", "value": 8.7, "label": "supplied"},
    {"attribute": "completed courses (sem 1-4)", "value": "BSBE:BT template sem 1-4", "label": "derived",
     "note": "data/kb/catalogue/programmes_2026.json BSBE:BT; grades unknown"},
    {"attribute": "current courses (sem 5)", "value": BSBE_TEMPLATE[5], "label": "derived",
     "note": "BSBE:BT sem 5 departmental courses; HSS-II and DE-1 choices unknown"},
    {"attribute": "slot courses", "value": UNKNOWN_SLOTS, "label": "unknown"},
    {"attribute": "individual grades", "value": None, "label": "unknown"},
    {"attribute": "goals", "value": SUPPLIED["primary_goals"] + ["game design (8 months)", "video editing (2 months)"],
     "label": "supplied"},
    {"attribute": "interests", "value": ["high-action game design", "game development", "YouTube content creation"],
     "label": "supplied"},
    {"attribute": "experience", "value": [SUPPLIED["youtube"], SUPPLIED["game_design_experience"],
                                          SUPPLIED["internship"], SUPPLIED["sde_preparation"],
                                          SUPPLIED["video_editing"]], "label": "supplied"},
    {"attribute": "weekly hours", "value": SUPPLIED["weekly_hours"], "label": "supplied"},
    {"attribute": "learning formats", "value": None, "label": "unknown"},
    {"attribute": "study windows / time of day", "value": None, "label": "unknown"},
    {"attribute": "credit cap preference", "value": None, "label": "unknown"},
    {"attribute": "programming / DSA level", "value": None, "label": "unknown",
     "note": "brief: no structured SDE prep; do not assume proficiency. ESC111 completion is the only course evidence"},
    {"attribute": "game-design skill level", "value": "has working experience (makes decent games)",
     "label": "supplied", "note": "level not measured; no assessment run"},
    {"attribute": "video-editing skill level", "value": "weak per viewer feedback", "label": "supplied",
     "note": "level not measured; no assessment run"},
]

# ---------------------------------------------------------------- the three tracks (KB ids found in Supabase)
TRACKS: dict[str, dict[str, Any]] = {
    "sde": {"label": "SDE placement", "goal_ids": ["g_software_sde", "track:SWE-02", "track:SWE-01"],
            "skills": {"sk_programming", "sk_dsa", "sk_algorithms", "sk_system_design", "sk_web_dev"},
            "queries": ["data structures and algorithms interview preparation", "software engineer placement",
                        "system design basics", "coding interview practice problems"]},
    "game": {"label": "Game development and design", "goal_ids": ["t1:G17", "competitive:10"],
             "skills": {"nc_game_mechanics_and_systems", "nc_real_time_engine_workflow",
                        "nc_programming_and_interaction_logic", "nc_3d_modeling_and_geometry",
                        "nc_materials_lighting_and_rendering", "nc_animation_and_technical_art",
                        "nc_physics_and_simulation", "nc_experience_framing", "cs_game_mechanics_and_systems",
                        "cs_gameplay_and_simulation", "cs_graphics_engineering"},
             "queries": ["game design", "game mechanics and level design", "game engine prototyping",
                         "computer graphics", "game development"]},
    "video": {"label": "Video editing", "goal_ids": ["t1:G16", "creative:G10"],
              "skills": {"nc_compositing_and_audiovisual_editing", "nc_editorial_foundations",
                         "nc_production_and_publishing", "nc_distribution_and_audience",
                         "nc_animation_and_motion_behavior", "nc_narrative_and_storyboarding",
                         "nc_screen_storytelling", "cs_compositing_and_audiovisual_editing",
                         "cs_screen_storytelling"},
              "queries": ["video editing", "audiovisual editing and compositing", "storytelling for video",
                          "motion graphics", "YouTube content creation"]},
}

# ---------------------------------------------------------------- the hard exclusion: mathematics
MATH_SKILLS = {"sk_eng_math", "sk_linear_algebra", "sk_probability", "sk_numerical", "sk_optimization",
               "nc_spatial_mathematics", "nc_strategy_game_mathematics", "cs_strategy_game_mathematics"}
MATH_TOPIC_RX = re.compile(r"(calculus|probab|matri|linear_alg|eng_math|statistic|numerical|optimi[sz]|series|"
                           r"differential|integral|vector_calc|limits)", re.I)
MATH_TITLE_RX = re.compile(
    r"\b(mathemat\w*|maths?|calculus|linear algebra|probability|statistic\w*|differential equations?|"
    r"numerical (methods?|analysis)|real analysis|complex analysis|matri(x|ces)|optimi[sz]ation|"
    r"discrete math\w*|game theory|integrals?|derivatives?|taylor series|limits?,|linear programming|"
    r"random variables?)\b", re.I)
PROGRAMMING_RX = re.compile(r"\b(programming|data structures?|algorithms?|software|computer)\b", re.I)


def math_reason(*, code: Optional[str] = None, title: Optional[str] = None, dept: Optional[str] = None,
                skills: Optional[list[str]] = None, topics: Optional[list[str]] = None) -> Optional[str]:
    """Why an item counts as mathematics, or None. Programming / algorithms / data structures are not mathematics,
    even when a maths department offers them (MTH409 Computer Programming and Data Structures)."""
    t = title or ""
    if t and PROGRAMMING_RX.search(t) and not re.search(r"\b(probab|statist|calculus|linear algebra)", t, re.I):
        return None
    if t and MATH_TITLE_RX.search(t):
        return f"title names mathematics ({MATH_TITLE_RX.search(t).group(0)!r})"
    if (dept or "").upper() == "MTH" or (code or "").upper().startswith(("MTH", "MSO")):
        return f"offered by the mathematics department ({code or dept})"
    hit = sorted(set(skills or []) & MATH_SKILLS)
    if hit:
        return f"teaches mathematics skills {hit}"
    tops = [x for x in topics or [] if MATH_TOPIC_RX.search(x)]
    if tops:
        return f"covers mathematics topics {tops}"
    return None
