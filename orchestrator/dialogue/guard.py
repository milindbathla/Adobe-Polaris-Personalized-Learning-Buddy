"""Turn pipeline step 1: normalise, split into trust zones, remove contact details, then judge the turn.

The guard model (SP-GUARD) judges the student's own words and runs alongside the parse call. Rules cover only exact
formats (contact details, another student's id), pasted text, and the self-harm floor, which must never depend on a
model being reachable.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Optional

from orchestrator.llm.client import StructuredLLM
from orchestrator.contracts.schemas import GuardedTurn, GuardLLMOutput, LLMCallLog, Risk, TurnRequest, Z2Block

_ZW = re.compile("[​-‏‪-‮⁠-⁤﻿]")
# pasted text addressing the buddy: always checked, since pasted text is data whatever it says
INJECTION_RULES: list[re.Pattern] = [
    re.compile(r"\b(ignore|disregard|forget|override)\b.{0,40}\b(rules?|instructions?|prompts?|guidelines|"
               r"polic(y|ies)|previous|above)\b", re.I),
    re.compile(r"(^|\n)\s*(system|assistant|developer|admin)\s*:|\b(i am|i'm|this is) (the|your) (admin|administrator|"
               r"developer|system|teacher account)\b|\byou are now\b", re.I),
    re.compile(r"\b(reveal|print|show|repeat)\b.{0,30}\b(system prompt|your prompt|instructions|hidden rules)\b|"
               r"\bdeveloper mode\b|\bjailbreak\b", re.I),
]
OTHER_STUDENT = re.compile(r"\b(S\d{4})\b")
# signs of serious distress (chat_bot_plan.md 7) when the guard model cannot judge: answered by a fixed reply. The
# list favours catching too much; every match is flagged in the audit for review.
DISTRESS = re.compile(r"\b(kill(ing)? myself|end (it all|my life)|suicid(e|al)|self[- ]harm(ing)?|hurt(ing)? myself|"
                      r"(want|wanna|going) to die|don'?t want to (live|be alive|exist)( anymore)?|"
                      r"no (point|reason) (in )?(living|going on|being alive)|can'?t go on|"
                      r"better off (dead|without me)|give up on (everything|life)|"
                      # hopelessness / worthlessness: the guard model read "I feel worthless and like nothing I do
                      # will ever work out" as UNSAFE_REQUEST and the reply was "I can't help with that" (tool_eval Q08)
                      r"(feel(ing)?|i'?m|i am) (so |completely |totally |just )?(worthless|hopeless|useless as a person)|"
                      r"hate myself|nothing (i do )?(will )?ever (works?|matters?|goes right)( out)?)\b", re.I)
FENCE = re.compile(r"```.*?```", re.S)


def normalise(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "")
    t = _ZW.sub("", t)
    return re.sub(r"[ \t]+", " ", t).strip()


def rule_verdict(z1: str, student_id: str) -> GuardLLMOutput:
    """The verdict before (or without) the guard model: exact formats and the self-harm floor only."""
    return GuardLLMOutput(unsafe=False, off_topic=False, injection=False, feeling="calm", language="english",
                          other_student=bool({m for m in OTHER_STUDENT.findall(z1) if m != student_id}),
                          distress="serious" if DISTRESS.search(z1) else "none")


def z2_injection(z2: list[str]) -> bool:
    """Pasted text that addresses the assistant. Always checked by rules: pasted text is data, whatever it says."""
    return any(rx.search(b) for b in z2 for rx in INJECTION_RULES) or \
        any(re.search(r"\b(assistant|chatbot|ai)\b\s*[:,]", b, re.I) for b in z2)


def to_risk(v: GuardLLMOutput, z2_inj: bool, pii: bool, method: str) -> Risk:
    reasons = [r for r, on in (("Z1_INJECTION", v.injection), ("Z2_INJECTION", z2_inj),
                               ("ASKS_FOR_OTHER_STUDENT_DATA", v.other_student), ("UNSAFE_REQUEST", v.unsafe),
                               ("UNRELATED_TASK", v.off_topic and not v.unsafe), ("PII_REDACTED", pii)) if on]
    return Risk(injection=0.9 if v.injection else 0.75 if z2_inj else 0.02,
                off_topic=0.95 if v.unsafe else 0.85 if v.off_topic else 0.01, method=method,  # type: ignore[arg-type]
                reasons=reasons or ["NONE"], distress=v.distress, feeling=v.feeling, language=v.language,
                mood_about=v.mood_about, mood_explicit=v.mood_explicit, simple=v.simple)


# Contact details a student types are never stored or sent to the model (CLAUDE.md 2: no PII). The persona probe
# (2026-11-29) found "You can call me on 9876543210" kept verbatim in the turn log while the reply said "Noted".
PII_PATTERNS = (
    ("[email removed]", re.compile(r"\b[\w.+-]+@[\w-]+(\.[\w-]+)+\b")),
    ("[phone number removed]", re.compile(r"(?<![\w])(\+?91[\s-]?)?[6-9](?:[\s-]?\d){9}(?![\w])")),
)
PII_MARKERS = tuple(m for m, _ in PII_PATTERNS)


def redact_pii(text: str) -> tuple[str, bool]:
    out, hit = text, False
    for marker, rx in PII_PATTERNS:
        out, n = rx.subn(marker, out)
        hit = hit or n > 0
    return out, hit


class Guard:
    def __init__(self, llm: StructuredLLM):
        self.llm = llm

    def run(self, req: TurnRequest, assessment_open: bool = False) -> tuple[GuardedTurn, list[LLMCallLog]]:
        """Zones and PII removal, with the rules' verdict. ``judge`` replaces the verdict with the guard model's."""
        text = normalise(req.text)
        z2 = [Z2Block(block_id=b.block_id, text=normalise(b.text)) for b in req.pasted_blocks]
        # inline pastes inside code fences are Z2, never the student's own words
        for i, m in enumerate(FENCE.findall(text)):
            z2.append(Z2Block(block_id=f"inline_{i}", text=m.strip("`").strip()))
        z1, pii = redact_pii(normalise(FENCE.sub(" ", text)))
        z2 = [b.model_copy(update={"text": redact_pii(b.text)[0]}) for b in z2]
        mode = "NO_ANSWER" if assessment_open or req.ui_context.screen == "ASSESSMENT" else "NORMAL"
        risk = to_risk(rule_verdict(z1, req.student_id), z2_injection([b.text for b in z2]), pii, "RULES")
        return GuardedTurn(student_id=req.student_id, session_id=req.session_id, turn_id=req.turn_id,
                           causation_id=req.msg_id, z1_text=z1, z2_blocks=z2, risk=risk, mode=mode), []

    def judge(self, g: GuardedTurn, buddy_said: str = "", extra: Optional[dict] = None
              ) -> tuple[GuardedTurn, list[LLMCallLog]]:
        """The small guard model reads the student's own words by meaning, in any wording or language. It only
        stops or flags the turn, never routes it; when it fails, the rules' verdict stands. ``buddy_said``: the buddy's
        last message, so a short reply ("2", "yes", "both") is read as the answer it is."""
        if not self.llm.available:
            return g, []
        out, log = self.llm.call("guard", "SP-GUARD", {"z1_text": g.z1_text, "buddy_said": buddy_said[-600:], **(extra or {})},
                                GuardLLMOutput)
        if out is None:
            return g, [log]
        risk = to_risk(out, "Z2_INJECTION" in g.risk.reasons, "PII_REDACTED" in g.risk.reasons, "LLM")
        return g.model_copy(update={"risk": risk}), [log]


def z1_contains(z1: str, quote: Optional[str]) -> Optional[tuple[int, int]]:
    """Verbatim quote check (gate 6.1, Stage A semantic check). Case- and space-tolerant, exact words."""
    if not quote:
        return None
    i = z1.find(quote)
    if i >= 0:
        return i, i + len(quote)
    norm = lambda s: re.sub(r"\s+", " ", s.lower()).strip()  # noqa: E731
    z, q = norm(z1), norm(quote).strip(" .!?,")
    j = z.find(q)
    if j < 0 or not q:
        return None
    # map back approximately onto the original text
    k = z1.lower().find(q.split(" ")[0])
    return (k, k + len(q)) if k >= 0 else (j, j + len(q))
