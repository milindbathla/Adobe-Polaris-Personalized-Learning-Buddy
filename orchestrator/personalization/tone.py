"""The personalization agent's tone note: how the orchestrator agent should sound in this turn's reply.

The guard model reads the student's mood as labels (distress, feeling, language). This turns them into one or two
plain sentences that go into the orchestrator agent's instructions, and the agent writes its reply with them. The
labels pick fixed sentences, so no student text reaches the instructions. Mood changes how the reply sounds, never
what the agent does.
"""
from __future__ import annotations

_GENTLE = ("The student sounds {f}. Be warm and gentle: acknowledge how they feel once, in a few words, then keep the "
           "reply short and simple. Never lecture, diagnose or tell them how to feel.")
FEELING = {
    "calm": "Keep the reply brief and direct.",
    "confident": "The student sounds confident. Keep the reply brief and direct.",
    "unsure": "The student sounds unsure. Be clear, and reassure them in a few words.",
    "anxious": _GENTLE.format(f="anxious"),
    "frustrated": _GENTLE.format(f="frustrated"),
    "low": _GENTLE.format(f="low"),
}
LANGUAGE = {
    "english": "Reply in English.",
    "hinglish": "They wrote in Hinglish: reply in Hinglish.",
    "hindi": "They wrote in Hindi: reply in Hindi.",
    "other": "Reply in the language they wrote in.",
}


def set_tracking(d: dict, on: bool, at: str) -> None:
    """Switch mood tracking in the orchestrator state. ``affect_since`` marks when it was last turned back on."""
    if on and not d.get("affect_tracking", True):
        d["affect_since"] = at
    d["affect_tracking"] = bool(on)


def tone_note(distress: str, feeling: str, language: str, tracking_on: bool = True) -> str:
    """``tracking_on`` is the student's mood-tracking setting: off, every turn reads as calm."""
    if not tracking_on:
        feeling = "calm"
    elif distress == "stressed" and feeling in ("calm", "confident", "unsure"):
        feeling = "anxious"
    return f"{FEELING.get(feeling, FEELING['calm'])} {LANGUAGE.get(language, LANGUAGE['other'])}"
