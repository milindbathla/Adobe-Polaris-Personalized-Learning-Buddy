"""The card contract the onboarding chat UI and the CLI both render (one card per turn).

A card is what the student sees under the buddy's line: a title, one or more fields, and the controls every card
has: a "Something else" free-text row, Skip, and dismiss (answer later). Field kinds follow the screens:

  choice     numbered options, pick one              ("Which is closest to what you mean by coding?")
  multi      numbered options, pick several
  tiles      multi-select tiles with a caption        ("Resume / I'll attach it next", "PORs / Clubs, councils")
  upload     a file picker                            ("Choose file")
  textarea   free text with a placeholder             ("Department, entry year, CPI, courses you've finished")
  number     a number
  confirm    yes / no style choice

A composite card ("Academic record details") carries several fields that answer several engine questions at
once; the conversation layer maps them back, one engine answer each.
"""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

FieldKind = Literal["choice", "multi", "tiles", "upload", "textarea", "number", "confirm"]


class _M(BaseModel):
    model_config = {"extra": "forbid"}


class CardOption(_M):
    key: str                       # what the student types or taps: "1", "2", ...
    value: str                     # the engine's option value
    label: str
    caption: str = ""              # the tile's second line
    icon: str = ""                 # a hint for the UI (resume, code, people, none, ...)
    preselected: bool = False


class CardField(_M):
    field_id: str                  # the engine question it answers
    kind: FieldKind
    prompt: str
    options: list[CardOption] = Field(default_factory=list)
    max_select: Optional[int] = None
    placeholder: str = ""
    upload_kind: Optional[str] = None
    min: Optional[float] = None
    max: Optional[float] = None
    something_else: bool = False   # the "✎ Something else" row (the engine's Other)
    skippable: bool = False
    context: dict[str, Any] = Field(default_factory=dict)   # an extraction summary to confirm, pros / cons, ...


class Card(_M):
    card_id: str
    title: str
    icon: str = ""
    fields: list[CardField]
    dismissible: bool = True       # ✕: answer later (the session pauses; nothing is lost)


class MemoryEvent(_M):
    """"Updated memory <slug>.md": an entry onboarding just wrote to the buddy's memory (provisional until the
    plan is built)."""
    entry_id: str
    slug: str
    text: str


class CardAnswer(_M):
    """What the UI sends back for one card. ``answers`` maps field_id -> the student's input for that field:
    {"selected": ["1"] | ["value"], "text": "...", "value": 7, "file": "<path>"}; a missing field is skipped."""
    card_id: str
    answers: dict[str, dict[str, Any]] = Field(default_factory=dict)
    skip: bool = False
    dismiss: bool = False


class Turn(_M):
    """One onboarding turn: what the buddy says, what it remembered, and the next card (or the end)."""
    session_id: str
    student_id: Optional[str] = None
    lines: list[str] = Field(default_factory=list)
    memory_events: list[MemoryEvent] = Field(default_factory=list)
    calendar_marks: list[str] = Field(default_factory=list)   # "Marked calendar: unavailable 15-22 Dec"
    card: Optional[Card] = None
    done: bool = False
    progress: dict[str, Any] = Field(default_factory=dict)
    error: Optional[str] = None    # an answer the engine refused, with its message; the same card is shown again
