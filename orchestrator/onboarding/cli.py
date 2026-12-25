"""Onboarding in the terminal, one card at a time, drawn like the chat UI.

    python -m orchestrator onboard [--session <id>]

Reads: a number (or several, "1,3"), free text (matched to an option, else "Something else"), a file path for an
upload, "s" to skip, "x" to answer later. Uses DATABASE_URL (or the dev Postgres) and, for the buddy's lines, the
LLM configured in .env through LiteLLM (template lines without one).
"""
from __future__ import annotations

import shutil
import textwrap
from typing import Optional

from .cards import Card, CardField, Turn

WIDTH = min(78, max(56, shutil.get_terminal_size((78, 24)).columns - 2))


def _box_line(text: str = "", right: str = "") -> str:
    inner = WIDTH - 4
    body = text[: inner - len(right) - 1] if right else text[:inner]
    return "│ " + body + " " * (inner - len(body) - len(right)) + right + " │"


def _wrap(text: str, indent: int = 0) -> list[str]:
    return textwrap.wrap(text, WIDTH - 6 - indent) or [""]


def render_field(f: CardField, first: bool, title: str) -> list[str]:
    out = []
    if f.prompt and (not first or f.prompt != title):
        out += [_box_line()] + [_box_line(x) for x in _wrap(f.prompt)]
    if f.kind in ("choice", "multi", "confirm"):
        for o in f.options:
            mark = "›" if o.preselected else " "
            lines = _wrap(o.label, 5)
            out.append(_box_line(f"{mark}{o.key:>2}  {lines[0]}"))
            out += [_box_line(f"     {x}") for x in lines[1:]]
        if f.kind == "multi":
            out.append(_box_line("     (pick one or more: 1,3)"))
    elif f.kind == "tiles":
        for o in f.options:
            out.append(_box_line(f" {o.key:>2}  [{o.label}]" + (f"  {o.caption}" if o.caption else "")))
        out.append(_box_line("     (pick any: 1,3)"))
    elif f.kind == "upload":
        out += [_box_line("   ┌───────────────┐"), _box_line("   │  ^ Choose file │  (type a file path)"),
                _box_line("   └───────────────┘")]
    elif f.kind == "textarea":
        inner = WIDTH - 12
        out += [_box_line("   ┌" + "─" * inner + "┐")]
        for x in textwrap.wrap(f.placeholder or "type your answer", inner - 2) or [""]:
            out.append(_box_line("   │ " + x + " " * (inner - 1 - len(x)) + "│"))
        out += [_box_line("   └" + "─" * inner + "┘")]
    elif f.kind == "number":
        rng = f" ({f.min:g} to {f.max:g})" if f.min is not None and f.max is not None else ""
        out.append(_box_line(f"   # a number{rng}"))
    if f.context.get("extraction"):
        out.append(_box_line("   " + str(f.context["extraction"])[:WIDTH - 10]))
    return out


def render_card(card: Card) -> str:
    close = " ✕ ┐" if card.dismissible else "─┐"
    if len(card.title) <= WIDTH - 12:
        top = "┌─ " + card.title + " "
        lines = [top + "─" * (WIDTH - len(top) - 4) + close]
    else:  # a long title wraps inside the card, under a plain top edge that still carries ✕
        lines = ["┌" + "─" * (WIDTH - 5) + close] + [_box_line(x) for x in _wrap(card.title)]
    for i, f in enumerate(card.fields):
        lines += render_field(f, i == 0, card.title)
    if any(f.something_else for f in card.fields) or any(f.skippable for f in card.fields):
        lines.append(_box_line())
        se = "✎  Something else …" if any(f.something_else for f in card.fields) else ""
        lines.append(_box_line(f" {se}", "[Skip]" if any(f.skippable for f in card.fields) else ""))
    lines.append("└" + "─" * (WIDTH - 2) + "┘")
    return "\n".join(lines)


def render_turn(t: Turn) -> str:
    out = []
    for ln in t.lines:
        w = textwrap.wrap(ln, WIDTH - 9) or [""]
        out.append("buddy ▸ " + w[0])
        out += ["        " + x for x in w[1:]]
    for e in t.memory_events:
        out.append(f"        ✓ Updated memory  {e.slug}")
    for m in t.calendar_marks:
        out.append(f"        ✓ Marked calendar  {m}")
    if t.error:
        out.append(f"        ! {t.error}")
    if t.card is not None:
        out.append(render_card(t.card))
        out.append("> number(s), type an answer, a file path to upload, s = skip, x = later")
    elif t.done:
        out.append(f"        ✓ Every question gone through ({t.progress.get('student_id') or t.student_id}): first plan "
                   "and study blocks written")
    return "\n".join(out)


def run(session_id: Optional[str] = None) -> int:
    from backend.app.db.database import database_url
    from onboarding.service import OnboardingService
    from orchestrator.api.app import build_orchestrator
    from orchestrator.llm.client import StructuredLLM

    from .conversation import OnboardingConversation

    llm = StructuredLLM()
    orc = build_orchestrator(llm=llm)
    svc = OnboardingService(database_url(), clock=orc.clock, on_commit=orc.ingest_onboarding,
                            event_sink=orc.receive_onboarding_event)
    conv = OnboardingConversation(svc, orc, llm)
    t = conv.current(session_id) if session_id else conv.start()
    print(f"(session {t.session_id}, student {t.student_id})\n")
    while True:
        print(render_turn(t))
        if t.done or t.card is None:
            return 0
        try:
            text = input("› ").strip()
        except (EOFError, KeyboardInterrupt):
            print(f"\n(paused: resume with  python -m orchestrator onboard --session {t.session_id})")
            return 0
        if not text:
            continue
        t = conv.reply(t.session_id, text)
        print()
