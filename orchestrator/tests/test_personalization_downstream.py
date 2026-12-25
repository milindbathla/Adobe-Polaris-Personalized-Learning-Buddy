"""Personalization -> the engines: the assessment engine's signals reach the learner profile, a stated
no-study day becomes a study-time card the recommender applies, a new time of day keeps the student's days, the
checklist's in-progress flag follows DONE, and the say-do observer never proposes an empty week."""
from __future__ import annotations


from .conftest import SID


def test_learner_profile_reads_the_assessment_engines_real_signal_rows(h, assessment_db):
    # the assessment engine reads the shared student record (D33): S2001 is a seeded student there
    eng = h.orc.engines
    eng.tool("assessment.register_student", {"student_id": "S2001"})
    real = eng.tool("assessment.get_signals", {"student_id": "S2001", "now": h.clock.t.isoformat()})
    assert isinstance(real["skills"], list) and "skill" in real["skills"][0]  # the engine's own format
    row = dict(real["skills"][0], engaged_attempts=6, fluency=0.7, calib_bias=0.25,
               mastery_low=0.9, mastery_mid=0.4, mastery_high=0.6)
    sig = {**real, "skills": [row] + real["skills"][1:]}
    calls = []
    orig = eng.tool

    def tool(name, args):
        if name == "assessment.get_signals":
            calls.append(args["student_id"])
            return sig
        return orig(name, args)

    eng.tool = tool
    h.orc.state.update(SID, lambda d: d.__setitem__("assessment_student_id", "S2001"))
    lp = h.orc.agent.learner_profile(SID)
    sk = row["skill"]
    assert calls == ["S2001"]  # asked under the student's recorded assessment id
    assert lp.fluency == {sk: 0.7} and lp.weak_band == {sk: "MID"} and lp.calib_bias == 0.25
    # untested skills (engaged_attempts 0) contribute nothing
    assert set(lp.weak_band) == {sk}


def test_a_new_time_of_day_keeps_the_days_the_student_studies_on(h):
    eng = h.orc.engines
    eng.tool("recommendation.update_preferences", {"student_id": SID, "now": h.clock.t.isoformat(), "replan": False,
                                                   "patch": {"study_windows": [{"days": [0, 1, 2, 3, 4, 5],
                                                                                "start": "18:00", "end": "22:00"}]}})
    patch = eng._pref_patch({"field": "preferred_windows", "value": ["07:00-10:00"]}, SID)
    assert patch == {"study_windows": [{"days": [0, 1, 2, 3, 4, 5], "start": "07:00", "end": "10:00"}]}


# ------------------------------------------------------------------ P7, P8, P10, P12
