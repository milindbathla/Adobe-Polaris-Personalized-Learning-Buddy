"""Attempt engine: turns one recorded evidence event into signals (doc: "Converting evaluations
into signals", "Layered error diagnosis", "Signal catalogue"). Fully deterministic.

Per attempt, in order:
  response time -> rapid guess -> score -> evidence weight w = e*h*k*j -> layer results ->
  failure layer (observed, else noisy-AND blame) -> per-skill shares -> Elo + BKT + Bloom-band
  mastery -> item difficulty -> calibration, misconceptions, fluency bookkeeping.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Optional

from . import config as C
from .profile import StudentProfile
from .schemas import Item
from .signals import (SkillState, accuracy_margin, blame_distribution, bkt_update, calibration, cbm_mark,
                      elo_update, evidence_weight, fluency, learning_gain, logit, p_hat_noisy_and, p_hat_single,
                      p_irt, p_recall, slip_for, wheel_spin)
from . import catalog as CAT
from .taxonomy import JUDGED_FORMATS, LAYERS, TARGET_TO_BAND, bloom_band

LAYER_ORDER = list(LAYERS)
HALF_LIFE_TOPIC_DAYS = 7.0  # placeholder topic default h_topic(s)
# Warm-up stopping rule (standard CAT): stop when SE(theta) <= cutoff; secondary: estimate stopped moving.
PRIOR_INFO_PER_VIRTUAL_ANSWER = 0.05
WARMUP_SE_CUTOFF = 1.1
WARMUP_DELTA_THETA_STOP = 0.05


@dataclass
class ItemLive:
    b: float
    n: int = 0


@dataclass
class Engine:
    profile: StudentProfile
    states: dict[str, SkillState] = field(default_factory=dict)
    items: dict[str, ItemLive] = field(default_factory=dict)
    outcomes: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    conf_pairs: dict[str, list[tuple[int, float]]] = field(default_factory=lambda: defaultdict(list))
    fluency_pairs: dict[str, list[tuple[float, float]]] = field(default_factory=lambda: defaultdict(list))
    layer_wrong: Counter = field(default_factory=Counter)
    wrong_total: int = 0
    misconceptions: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    half_life: dict[str, float] = field(default_factory=dict)
    last_practice: dict[str, str] = field(default_factory=dict)
    frozen: dict[str, tuple[float, float]] = field(default_factory=dict)  # skill -> (theta, P(L)) at window start

    @classmethod
    def from_profile(cls, p: StudentProfile) -> "Engine":
        e = cls(p)
        for s in list(p.priors):
            e.ensure(s)
        return e

    def ensure(self, skill: str) -> SkillState:
        """The skill's state, seeded from the student's prior the first time the skill is met (an item on a skill
        outside the student's scope, or a skill added to the catalogue since the state was saved)."""
        if skill not in self.states:
            pr = self.profile.priors[skill]
            self.states[skill] = SkillState.from_prior(skill, pr.p_l0, pr.n0)
            self.half_life.setdefault(skill, HALF_LIFE_TOPIC_DAYS * 1.0)  # person multiplier starts neutral
        return self.states[skill]

    # ------------------------------------------------------------------ predictions
    def register(self, item: Item) -> None:
        self.items.setdefault(item.item_id, ItemLive(item.difficulty_b0))
        for s in dict.fromkeys([item.skill_primary, *item.skill_ids, *(ly.skill_id for ly in item.layers)]):
            if s:
                self.ensure(s)

    def predict(self, item: Item, frozen: bool = False) -> float:
        self.register(item)
        b, c = self.items[item.item_id].b, item.guess_c

        def st(s: str) -> tuple[float, float]:
            if frozen and s in self.frozen:
                return self.frozen[s]
            return self.states[s].theta, self.states[s].p_l

        layer_skills = [ly.skill_id for ly in item.layers]
        if len(set(layer_skills)) > 1:
            return p_hat_noisy_and([st(s)[1] for s in layer_skills], slip_for(item.skill_primary), c)
        th, pl = st(item.skill_primary)
        return p_hat_single(th, b, c, pl, slip_for(item.skill_primary))

    def freeze_window(self) -> None:
        self.frozen = {s: (v.theta, v.p_l) for s, v in self.states.items()}

    def theta_se(self, skill: str, served: list[Item]) -> float:
        """CAT standard error: prior information (n0 virtual answers) plus Rasch item information."""
        n0 = self.profile.priors[skill].n0
        info = PRIOR_INFO_PER_VIRTUAL_ANSWER * n0  # placeholder: virtual answers weigh less than real ones
        for it in served:
            p = p_irt(self.states[skill].theta, self.items[it.item_id].b, it.guess_c)
            info += p * (1 - p)
        return 1 / math.sqrt(info)

    # ------------------------------------------------------------------ the update
    def process(self, item: Item, ev: dict[str, Any], p_hat: float) -> dict[str, Any]:
        """ev = raw evidence event. Returns every computed field for the attempt row."""
        self.register(item)
        live = self.items[item.item_id]
        rt = max(0.1, ev["response_time_s"])
        rapid = rt <= item.rapid_guess_s
        score, score_note = self._score(item, ev)
        correct = score >= 0.5
        judged = item.format in JUDGED_FORMATS
        judge_agree = ev.get("judge_agree", True)
        e = 0.0 if rapid else 1.0
        h = C.HINT_FACTOR ** ev.get("hints_requested", 0)
        k = C.LOW_CONF_CORRECT_FACTOR if (correct and ev.get("confidence") == 1) else 1.0
        j = 1.0 if (not judged or judge_agree) else C.JUDGE_DISAGREE_FACTOR
        w = evidence_weight(rt, item.rapid_guess_s, ev.get("hints_requested", 0), correct, ev.get("confidence"),
                            judged, judge_agree)

        layer_results, observed_fail, how = self._layer_results(item, ev, score)
        blame: dict[str, float] = {}
        failure_layer = ""
        if score < 1.0 and not rapid:
            if observed_fail:
                failure_layer, blame = observed_fail, {observed_fail: 1.0}
            else:
                ps = [self.states[ly.skill_id].p_l for ly in item.layers]
                dist = blame_distribution(ps)
                blame = {ly.layer: round(d, 3) for ly, d in zip(item.layers, dist)}
                failure_layer = max(blame, key=blame.get)
                how = "noisy-AND blame (no direct layer evidence)"
            self.wrong_total += 1
            self.layer_wrong[failure_layer] += 1

        # per-skill shares
        shares: dict[str, float] = defaultdict(float)
        if correct or not blame:
            if item.skill_secondary:
                shares[item.skill_primary] += 1 - C.SECONDARY_SKILL_SHARE
                shares[item.skill_secondary] += C.SECONDARY_SKILL_SHARE
            else:
                shares[item.skill_primary] += 1.0
        else:
            skill_of = {ly.layer: ly.skill_id for ly in item.layers}
            for ly, bshare in blame.items():
                shares[skill_of.get(ly, item.skill_primary)] += bshare

        updates = {}
        b_before = live.b
        for s, share in shares.items():
            st = self.states[s]
            before = (st.theta, st.p_l, dict(st.mastery))
            st.apply(score, w, live.b, item.guess_c, item.bloom_level, rt, item.expected_time_s,
                     ev.get("confidence"), share)
            updates[s] = {"share": round(share, 3), "theta": [round(before[0], 3), round(st.theta, 3)],
                          "P(L)": [round(before[1], 3), round(st.p_l, 3)],
                          f"mastery_{bloom_band(item.bloom_level)}": [
                              round(before[2].get(bloom_band(item.bloom_level), 0), 3),
                              round(st.mastery[bloom_band(item.bloom_level)], 3)]}
        # item difficulty (Elo, item side)
        _, live.b = elo_update(self.states[item.skill_primary].theta, live.b, item.guess_c, score, w,
                               self.states[item.skill_primary].n, live.n)
        live.n += 1 if w > 0 else 0

        s0 = item.skill_primary
        if w > 0:
            self.outcomes[s0].append(score)
            if correct:
                self.fluency_pairs[s0].append((item.expected_time_s, rt))
        if ev.get("confidence"):
            self.conf_pairs[s0].append((ev["confidence"], score))
        misconception = ""
        if ev.get("option_chosen"):
            opt = next((o for o in item.options if o.option_id == ev["option_chosen"]), None)
            if opt is not None and not opt.correct and opt.misconception_id:
                misconception = opt.misconception_id
                self.misconceptions[s0].append(misconception)
        self.last_practice[s0] = ev["t_submitted"]
        if item.cell.get("assessment_type") == "review":
            from .signals import half_life_update
            self.half_life[s0] = half_life_update(self.half_life[s0], correct)

        return {
            "rapid_guess": rapid, "score": round(score, 3), "score_note": score_note,
            "evidence_weight": round(w, 3), "w_factors": f"e={e:g} h={h:g} k={k:g} j={j:g}",
            "cbm_mark": cbm_mark(ev["confidence"], correct) if ev.get("confidence") else "",
            "layer_results": layer_results, "layer_evidence": how, "failure_layer": failure_layer,
            "blame_distribution": blame, "misconception": misconception, "skill_updates": updates,
            "item_b_before": round(b_before, 3), "item_b_after": round(live.b, 3),
        }

    def apply_external(self, skill: str, y: float, w: float, bloom_level: int, observed_at: str,
                       misconceptions: Optional[list[str]] = None) -> dict[str, Any]:
        """Evidence from another engine (a teach-back session, D52) on one skill: the same per-skill update a quiz
        attempt makes, with no item behind it. BKT P(L) and the Bloom band's mastery move with score y at weight w;
        theta moves against a neutral difficulty (the student's own theta); an explanation cannot be guessed
        (bkt_update floors the guess rate); time credit is neutral. It counts as one scored outcome, so enough of
        them make the skill tested for the recommender (n_attempts_total, D36)."""
        st = self.ensure(skill)
        before = (st.theta, st.p_l, dict(st.mastery))
        st.apply(y, w, st.theta, 0.0, bloom_level, 1.0, 1.0, None, 1.0)
        if w > 0:
            self.outcomes[skill].append(round(float(y), 4))
        self.last_practice[skill] = observed_at
        # a misconception the other engine saw and the student left uncorrected (a teach-back's open rubric
        # misconception, D55) is recorded on the skill exactly as a chosen MCQ distractor's is
        for m in misconceptions or []:
            self.misconceptions[skill].append(str(m))
            self.layer_wrong["L2"] += 1
            self.wrong_total += 1
        band = bloom_band(bloom_level)
        return {"skill": skill, "theta": [round(before[0], 4), round(st.theta, 4)],
                "P(L)": [round(before[1], 4), round(st.p_l, 4)],
                f"mastery_{band}": [round(before[2].get(band, 0.0), 4), round(st.mastery[band], 4)]}

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _score(item: Item, ev: dict[str, Any]) -> tuple[float, str]:
        f = item.format
        if f.startswith("mcq_"):
            correct = next((o.option_id for o in item.options if o.correct), None)
            return (1.0 if ev.get("option_chosen") == correct else 0.0), f"chose {ev.get('option_chosen')}, key {correct}"
        if f in ("numeric", "staged"):
            return (1.0 if ev.get("final_correct") else 0.0), "final value vs key (tolerance)"
        if f == "code":
            tr = ev.get("test_results") or []
            return (sum(tr) / len(tr) if tr else 0.0), f"{sum(tr)}/{len(tr)} unit tests pass"
        crit = ev.get("criterion_credit") or {}
        total = sum(r.weight for r in item.rubric) or 1.0
        got = sum(r.weight * crit.get(r.criterion_id, 0.0) for r in item.rubric)
        return got / total, f"rubric {got:g}/{total:g} (criterion weights)"

    @staticmethod
    def _layer_results(item: Item, ev: dict[str, Any], score: float) -> tuple[dict[str, str], str, str]:
        res = {ly.layer: "not observed" for ly in item.layers}
        fail, how = "", ""
        if ev.get("stage_results"):
            for st in item.stages:
                ok = ev["stage_results"].get(st.stage_id)
                if ok is not None and st.layer in LAYERS:
                    res[st.layer] = "pass" if ok else "fail"
            fails = [ly for ly in LAYER_ORDER if res.get(ly) == "fail"]
            if fails:
                fail, how = fails[0], "staged checkpoints"
        if not fail and ev.get("option_chosen"):
            opt = next((o for o in item.options if o.option_id == ev["option_chosen"]), None)
            if opt is not None and not opt.correct and opt.failed_layer in LAYERS:
                fail, how = opt.failed_layer, f"diagnostic distractor {opt.option_id}"
                res[fail] = "fail"
        if not fail and ev.get("criterion_credit"):
            failed = [r.layer for r in item.rubric if ev["criterion_credit"].get(r.criterion_id, 1) < 0.5
                      and r.layer in LAYERS]
            if failed:
                fail = sorted(failed, key=LAYER_ORDER.index)[0]
                how = "layer-tagged rubric criteria"
                for ly in failed:
                    res[ly] = "fail"
        if not fail and score < 1.0 and ev.get("observed_layer_hint") in LAYERS:
            fail, how = ev["observed_layer_hint"], "numeric answer off by a power of ten (units/reporting)"
            res[fail] = "fail"
        if not fail and score < 1.0 and ev.get("restate_choice_correct") is False:
            fail, how = "L1", "restate check answered wrongly"
            res["L1"] = "fail"
        if fail:
            for ly in item.layers:
                if LAYER_ORDER.index(ly.layer) < LAYER_ORDER.index(fail) and res[ly.layer] == "not observed":
                    res[ly.layer] = "pass (inferred: before failing layer)"
        elif score >= 1.0:
            res = {k: "pass" for k in res}
        return res, fail, how

    # ------------------------------------------------------------------ signal snapshot
    def snapshot(self, now_iso: str) -> list[dict[str, Any]]:
        from datetime import datetime

        rows = []
        now = datetime.fromisoformat(now_iso)
        for s in self.states:
            st = self.states[s]
            outs = self.outcomes.get(s, [])
            cal = calibration(self.conf_pairs.get(s, []))
            lo, hi = accuracy_margin(sum(1 for y in outs if y >= 0.5), sum(1 for y in outs if y < 0.5))
            days = 0.0
            if s in self.last_practice:
                days = (now - datetime.fromisoformat(self.last_practice[s])).total_seconds() / 86400
            rows.append({
                "skill": s, "skill_name": CAT.get().name(s) if CAT.installed() else s,
                "theta": round(st.theta, 3), "p_mastery": round(st.p_l, 3),
                "p_next": round(st.p_l * (1 - slip_for(s)) + (1 - st.p_l) * 0.25, 3),
                "mastery_low": round(st.mastery["low"], 3), "mastery_mid": round(st.mastery["mid"], 3),
                "mastery_high": round(st.mastery["high"], 3),
                "mastered_low": st.mastered("low"), "mastered_mid": st.mastered("mid"),
                "mastered_high": st.mastered("high"), "engaged_attempts": st.engaged,
                "band_correct": dict(st.band_correct), "calib_bias": round(cal["calib_bias"], 3),
                "brier": "" if cal["brier"] is None else round(cal["brier"], 3),
                "confident_error": cal["confident_error"], "open_confident_error_flag": st.open_confident_error,
                "accuracy_margin_90": f"{lo:.2f}-{hi:.2f}" if outs else "",
                "fluency": "" if fluency(self.fluency_pairs.get(s, [])) is None
                else round(fluency(self.fluency_pairs[s]), 3),
                "wheel_spin": wheel_spin(outs), "misconception_tags": ";".join(self.misconceptions.get(s, [])),
                "half_life_days": self.half_life[s], "last_practiced_at": self.last_practice.get(s, ""),
                "p_recall_now": round(p_recall(days, self.half_life[s]), 3) if s in self.last_practice else "",
                "n_attempts_total": len(outs),
            })
        return rows

    def layer_error_rate(self) -> dict[str, float]:
        return {ly: round(self.layer_wrong[ly] / self.wrong_total, 3) for ly in LAYERS} if self.wrong_total else {}

    def goal_readiness(self, goal: str) -> float:
        """Required skill x band cells mastered, weighted by target (the goal's targets in the catalogue)."""
        g = CAT.get().goals.get(goal)
        tg = g.targets if g else {}
        num = den = 0.0
        for s, t in tg.items():
            if t <= 0:
                continue
            bands = ["low", "mid", "high"][:t]
            st = self.states.get(s)
            num += t * (sum(st.mastered(b) for b in bands) / len(bands) if st else 0.0)
            den += t
        return round(num / den, 3) if den else 0.0

    def learning_gain(self, observed: list[float], frozen_pred: list[float]) -> dict[str, Any]:
        m, lo, hi = learning_gain(observed, frozen_pred)
        return {"learning_gain": round(m, 3), "ci95": f"{lo:.2f}..{hi:.2f}" if math.isfinite(hi) else "n<2",
                "learning_declared": bool(math.isfinite(lo) and lo > 0)}


__all__ = ["Engine", "TARGET_TO_BAND", "logit", "bkt_update"]


# ---------------------------------------------------------------------------
# JSON persistence (pure-JSON state, same convention as the other components)
# ---------------------------------------------------------------------------

def engine_to_dict(e: Engine) -> dict[str, Any]:
    return {
        "schema": "assessment_engine_state/1",
        "student_id": e.profile.respondent_id,
        "states": {s: {"p_l": st.p_l, "theta": st.theta, "n": st.n, "mastery": st.mastery,
                       "band_correct": st.band_correct, "engaged": st.engaged,
                       "open_confident_error": st.open_confident_error} for s, st in e.states.items()},
        "items": {i: {"b": v.b, "n": v.n} for i, v in e.items.items()},
        "outcomes": dict(e.outcomes), "conf_pairs": {k: [list(p) for p in v] for k, v in e.conf_pairs.items()},
        "fluency_pairs": {k: [list(p) for p in v] for k, v in e.fluency_pairs.items()},
        "layer_wrong": dict(e.layer_wrong), "wrong_total": e.wrong_total,
        "misconceptions": dict(e.misconceptions), "half_life": e.half_life, "last_practice": e.last_practice,
        "frozen": {k: list(v) for k, v in e.frozen.items()},
    }


def engine_from_dict(profile: StudentProfile, d: dict[str, Any]) -> Engine:
    e = Engine.from_profile(profile)  # seeds any skill missing from the saved state from the prior
    for s, v in (d.get("states") or {}).items():
        if not CAT.installed() or CAT.get().has(s):  # a skill dropped from the catalogue is not restored
            st = e.ensure(s)
            st.p_l, st.theta, st.n = v["p_l"], v["theta"], v["n"]
            st.mastery, st.band_correct = dict(v["mastery"]), dict(v["band_correct"])
            st.engaged, st.open_confident_error = v["engaged"], v["open_confident_error"]
    e.items = {i: ItemLive(v["b"], v["n"]) for i, v in (d.get("items") or {}).items()}
    e.outcomes = defaultdict(list, {k: list(v) for k, v in (d.get("outcomes") or {}).items()})
    e.conf_pairs = defaultdict(list, {k: [tuple(p) for p in v] for k, v in (d.get("conf_pairs") or {}).items()})
    e.fluency_pairs = defaultdict(list, {k: [tuple(p) for p in v]
                                         for k, v in (d.get("fluency_pairs") or {}).items()})
    e.layer_wrong = Counter(d.get("layer_wrong") or {})
    e.wrong_total = int(d.get("wrong_total") or 0)
    e.misconceptions = defaultdict(list, {k: list(v) for k, v in (d.get("misconceptions") or {}).items()})
    e.half_life.update({k: v for k, v in (d.get("half_life") or {}).items() if k in e.states})
    e.last_practice = dict(d.get("last_practice") or {})
    e.frozen = {k: tuple(v) for k, v in (d.get("frozen") or {}).items()}
    return e
