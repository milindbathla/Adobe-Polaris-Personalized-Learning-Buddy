"""Deterministic signal engine (doc: "Predicting accuracy", "Layered error diagnosis",
"Converting evaluations into signals", "Calibration without simulation").

Nothing the LLM says is counted as a score: every function here is a closed-form
formula on logged inputs, so any signal can be recomputed from the attempt log.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from statistics import NormalDist
from typing import Iterable, Sequence

from . import config as C
from . import catalog as CAT
from .taxonomy import bloom_band


def sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def slip_for(skill: str) -> float:
    """Calculation-heavy skills (the catalogue's code and quant families) slip more often (doc: 0.10 vs 0.05)."""
    calc = CAT.get().calc_heavy(skill) if CAT.installed() else True
    return C.BKT_S_CALCULATION if calc else C.BKT_S_CONCEPTUAL


# ---------------------------------------------------------------------------
# Predictions
# ---------------------------------------------------------------------------

def p_irt(theta: float, b: float, c: float) -> float:
    return c + (1 - c) * sigmoid(theta - b)


def p_bkt(p_l: float, slip: float, c: float) -> float:
    return p_l * (1 - slip) + (1 - p_l) * c


def p_hat_single(theta: float, b: float, c: float, p_l: float, slip: float, omega: float = C.BLEND_OMEGA) -> float:
    return omega * p_irt(theta, b, c) + (1 - omega) * p_bkt(p_l, slip, c)


def p_hat_noisy_and(layer_p_l: Sequence[float], slip: float, c: float) -> float:
    """Conjunctive (DINA-style): p = c + (1 - S - c) * prod P(L_k)."""
    return c + (1 - slip - c) * math.prod(layer_p_l)


def expected_score(p_hats: Iterable[float]) -> tuple[float, float]:
    """Sum of p_hat and +/- sqrt(sum p(1-p))."""
    ps = list(p_hats)
    return sum(ps), math.sqrt(sum(p * (1 - p) for p in ps))


# ---------------------------------------------------------------------------
# Per-attempt updates
# ---------------------------------------------------------------------------

def evidence_weight(response_time_s: float, rapid_guess_s: float, hints: int, correct: bool, confidence: int | None,
                    judged: bool = False, judge_agree: bool = True) -> float:
    e = 0.0 if response_time_s <= rapid_guess_s else 1.0
    h = C.HINT_FACTOR ** max(0, hints)
    k = C.LOW_CONF_CORRECT_FACTOR if (correct and confidence == 1) else 1.0
    j = 1.0 if (not judged or judge_agree) else C.JUDGE_DISAGREE_FACTOR
    return e * h * k * j


def elo_update(theta: float, b: float, c: float, y: float, w: float, n_s: float, n_i: float
               ) -> tuple[float, float]:
    """theta += w(y-P)/(a + b n_s); item b -= w(y-P)/(a + b n_i)."""
    p = p_irt(theta, b, c)
    theta_new = theta + w * (y - p) / (C.ELO_A + C.ELO_B * n_s)
    b_new = b + w * (p - y) / (C.ELO_A + C.ELO_B * n_i)
    return theta_new, b_new


def bkt_update(p_l: float, y: float, slip: float, guess: float, w: float, learn: float = C.BKT_T) -> float:
    """Standard BKT posterior + transition; a down-weighted attempt moves only w of the way.

    G is floored at BKT_G_MIN: with G = 0 (numeric/code items) a single correct answer would set
    P(L) = 1, and from 1 no wrong answer could ever lower it. P(L) is also kept inside (0, 1).

    Partial credit (0 < y < 1, e.g. 1 of 5 unit tests, half the rubric) blends the correct and wrong
    posteriors by y instead of rounding at 0.5, so a 0.2 answer is not treated as a total failure.
    """
    g = min(max(guess, C.BKT_G_MIN), C.BKT_G_CAP)
    p_l = min(max(p_l, C.BKT_P_MIN), C.BKT_P_MAX)
    y = min(max(y, 0.0), 1.0)
    post_right = p_l * (1 - slip) / (p_l * (1 - slip) + (1 - p_l) * g)
    post_wrong = p_l * slip / (p_l * slip + (1 - p_l) * (1 - g))
    post = y * post_right + (1 - y) * post_wrong
    post = post + (1 - post) * learn
    return min(max(p_l + w * (post - p_l), C.BKT_P_MIN), C.BKT_P_MAX)


def p_next(p_l: float, slip: float, guess: float) -> float:
    return p_l * (1 - slip) + (1 - p_l) * min(max(guess, C.BKT_G_MIN), C.BKT_G_CAP)


def mastery_update(m: float, y: float, w: float, response_time_s: float, expected_time_s: float,
                   alpha: float = C.MASTERY_ALPHA) -> float:
    f = 1.0 if response_time_s <= C.TIME_CREDIT_LIMIT * expected_time_s else C.TIME_CREDIT_SLOW
    return (1 - alpha * w) * m + alpha * w * y * f


def fluency(attempts: Iterable[tuple[float, float]]) -> float | None:
    """Mean over engaged correct attempts of (expected log time - actual log time). > 0 = faster."""
    rs = [math.log(e) - math.log(a) for e, a in attempts if e > 0 and a > 0]
    return sum(rs) / len(rs) if rs else None


# ---------------------------------------------------------------------------
# Confidence calibration (certainty-based marking)
# ---------------------------------------------------------------------------

def cbm_mark(confidence: int, correct: bool) -> int:
    good, bad = C.CBM_MARKS[confidence]
    return good if correct else bad


def calibration(pairs: Sequence[tuple[int, float]]) -> dict[str, float | int | None]:
    """pairs = [(confidence 1..3, score 0..1)]."""
    if not pairs:
        return {"calib_bias": 0.0, "brier": None, "confident_error": 0}
    claimed = [C.CONF_CLAIMED_P[c] for c, _ in pairs]
    scores = [s for _, s in pairs]
    return {
        "calib_bias": sum(claimed) / len(claimed) - sum(scores) / len(scores) if len(pairs) >= 10 else 0.0,
        "brier": sum((p - y) ** 2 for p, y in zip(claimed, scores)) / len(pairs),
        "confident_error": sum(1 for c, s in pairs if c == 3 and s < 0.5),
    }


def accuracy_margin(correct: float, wrong: float, level: float = 0.90) -> tuple[float, float]:
    """90% interval on accuracy from Beta(1+correct, 1+wrong); normal approximation to the Beta."""
    a, b = 1 + correct, 1 + wrong
    mean = a / (a + b)
    sd = math.sqrt(a * b / ((a + b) ** 2 * (a + b + 1)))
    z = NormalDist().inv_cdf(0.5 + level / 2)
    return max(0.0, mean - z * sd), min(1.0, mean + z * sd)


# ---------------------------------------------------------------------------
# Layered blame
# ---------------------------------------------------------------------------

def blame_distribution(layer_p: Sequence[float]) -> list[float]:
    """P(layer k failed first | wrong) proportional to (1 - p_k) * prod_{j<k} p_j."""
    raw, run = [], 1.0
    for p in layer_p:
        raw.append((1 - p) * run)
        run *= p
    z = sum(raw) or 1.0
    return [r / z for r in raw]


# ---------------------------------------------------------------------------
# Learning or not
# ---------------------------------------------------------------------------

def learning_gain(observed: Sequence[float], predicted: Sequence[float]) -> tuple[float, float, float]:
    """Mean(observed - frozen prediction) over the window, with a 95% normal interval."""
    n = len(observed)
    if n == 0:
        return 0.0, 0.0, 0.0
    d = [o - p for o, p in zip(observed, predicted)]
    m = sum(d) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in d) / (n - 1)) if n > 1 else 0.0
    half = 1.96 * sd / math.sqrt(n) if n > 1 else float("inf")
    return m, m - half, m + half


def wheel_spin(outcomes: Sequence[float]) -> bool:
    """10+ attempts without 3 correct in a row (Beck and Gong)."""
    if len(outcomes) < C.WHEEL_SPIN_ATTEMPTS:
        return False
    run = best = 0
    for y in outcomes:
        run = run + 1 if y >= 0.5 else 0
        best = max(best, run)
    return best < C.WHEEL_SPIN_STREAK


def learning_rate(outcomes: Sequence[float]) -> float | None:
    """Slope of log-odds accuracy per opportunity (least squares on smoothed cumulative accuracy)."""
    n = len(outcomes)
    if n < C.LEARNING_WINDOW:
        return None
    ys, hits = [], 0.5
    for i, y in enumerate(outcomes, 1):
        hits += y
        ys.append(logit(hits / (i + 1)))
    xs = list(range(1, n + 1))
    mx, my = sum(xs) / n, sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den if den else None


# ---------------------------------------------------------------------------
# Half-life
# ---------------------------------------------------------------------------

def p_recall(days_since: float, half_life_days: float) -> float:
    return 2 ** (-days_since / half_life_days)


def half_life_update(h: float, correct: bool) -> float:
    return h * 2 if correct else h / 2


# ---------------------------------------------------------------------------
# Brier score + Murphy decomposition; analytic curves
# ---------------------------------------------------------------------------

def brier(ps: Sequence[float], ys: Sequence[float], bins: int = 10) -> dict[str, float]:
    n = len(ps)
    if n == 0:
        return {"brier": float("nan"), "rel": float("nan"), "res": float("nan"), "unc": float("nan")}
    bs = sum((p - y) ** 2 for p, y in zip(ps, ys)) / n
    base = sum(ys) / n
    rel = res = 0.0
    for k in range(bins):
        idx = [i for i, p in enumerate(ps) if (k / bins) <= p < ((k + 1) / bins) or (k == bins - 1 and p == 1.0)]
        if not idx:
            continue
        pk = sum(ps[i] for i in idx) / len(idx)
        ok = sum(ys[i] for i in idx) / len(idx)
        rel += len(idx) * (pk - ok) ** 2
        res += len(idx) * (ok - base) ** 2
    return {"brier": bs, "rel": rel / n, "res": res / n, "unc": base * (1 - base)}


def expected_curve(p_l0: float, n: int, slip: float = 0.1, guess: float = 0.2, learn: float = C.BKT_T
                   ) -> list[float]:
    """E[y_n] for n = 0..n-1 from P(L_n) = 1 - (1 - P(L0))(1 - T)^n."""
    out = []
    for i in range(n):
        pl = 1 - (1 - p_l0) * (1 - learn) ** i
        out.append(pl * (1 - slip) + (1 - pl) * guess)
    return out


def opportunities_to_mastery(p_l0: float, learn: float = C.BKT_T, bar: float = C.P_MASTERY_BAR) -> int:
    """n* = ceil(ln((1 - bar) / (1 - P(L0))) / ln(1 - T))."""
    if p_l0 >= bar:
        return 0
    return math.ceil(math.log((1 - bar) / (1 - p_l0)) / math.log(1 - learn))


# ---------------------------------------------------------------------------
# Item difficulty from live responses (rung 4)
# ---------------------------------------------------------------------------

def difficulty_from_responses(b_prior: float, theta_mean: float, n_correct: int, n: int, c: float,
                              prior_strength: float = 5.0) -> float:
    """Beta prior on proportion correct centred on the prior difficulty, then b = theta_bar - logit((p-c)/(1-c))."""
    p0 = p_irt(theta_mean, b_prior, c)
    p = (prior_strength * p0 + n_correct) / (prior_strength + n)
    q = min(max((p - c) / (1 - c), 1e-3), 1 - 1e-3)
    return theta_mean - logit(q)


# ---------------------------------------------------------------------------
# Student x skill state (seeded from the pooled prior)
# ---------------------------------------------------------------------------

@dataclass
class SkillState:
    skill: str
    p_l: float
    theta: float
    n: float
    mastery: dict[str, float] = field(default_factory=dict)        # per Bloom band
    band_correct: dict[str, int] = field(default_factory=lambda: {"low": 0, "mid": 0, "high": 0})
    engaged: int = 0
    open_confident_error: bool = False

    @classmethod
    def from_prior(cls, skill: str, p_l0: float, n0: float, avg_c: float = 0.25) -> "SkillState":
        theta = logit(p_l0)
        m0 = p_hat_single(theta, 0.0, avg_c, p_l0, slip_for(skill))  # p_hat for an average-difficulty item
        return cls(skill, p_l0, theta, n0, {"low": m0, "mid": m0, "high": m0})

    def mastered(self, band: str, tau: float = C.MASTERY_TAU) -> bool:
        return (self.mastery.get(band, 0) >= tau and self.p_l >= C.P_MASTERY_BAR and self.engaged >= 3
                and self.band_correct.get(band, 0) >= 2 and not self.open_confident_error)

    def apply(self, y: float, w: float, item_b: float, c: float, bloom_level: int, rt: float, expected: float,
              confidence: int | None = None, share: float = 1.0) -> None:
        """One attempt's update for this skill (share = 0.7 / 0.3 for primary / secondary)."""
        ws = w * share
        self.theta, _ = elo_update(self.theta, item_b, c, y, ws, self.n, 0)
        self.p_l = bkt_update(self.p_l, y, slip_for(self.skill), c, ws)
        band = bloom_band(bloom_level)
        self.mastery[band] = mastery_update(self.mastery.get(band, 0.0), y, ws, rt, expected)
        if w > 0:
            self.engaged += 1
            self.n += 1
            if y >= 0.5:
                self.band_correct[band] = self.band_correct.get(band, 0) + 1
        if confidence == 3 and y < 0.5:
            self.open_confident_error = True
