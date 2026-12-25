from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence


@dataclass
class Segment:
    """One piece of content extracted from a source file: text, or an image."""
    label: str                 # e.g. "page 3", "slide 2", "document"
    text: str = ""
    image_b64: str | None = None
    image_mime: str = "image/png"

    @property
    def has_image(self) -> bool:
        return bool(self.image_b64)

    @property
    def char_count(self) -> int:
        return len(self.text)


@dataclass
class Document:
    """Extracted content from an input document or note."""
    name: str
    segments: list[Segment] = field(default_factory=list)
    source_path: Path | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def total_characters(self) -> int:
        return sum(s.char_count for s in self.segments)

    @property
    def image_count(self) -> int:
        return sum(1 for s in self.segments if s.has_image)

    @property
    def preview_text(self) -> str:
        all_text = " ".join(s.text for s in self.segments if s.text)
        return (all_text[:200] + "...") if len(all_text) > 200 else all_text


@dataclass
class Chunk:
    """A bounded segment of content sent in a single LLM request."""
    source: str
    location: str              # e.g. "pages 1-4", "slide 3"
    text: str
    images: list[Segment] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)  # segment labels inside this chunk
    context: str = ""          # heading carried over from the previous chunk


def _norm(s: str) -> str:
    """
    Normalize text for card deduplication. Keeps every script and every math
    symbol: only case, spacing and trailing punctuation are ignored.
    """
    s = unicodedata.normalize("NFKC", s).casefold()
    return " ".join(s.split()).rstrip(" ?.!:;。？！।")


CARD_TYPES = ("basic", "definition", "cloze", "list")
DIFFICULTIES = ("easy", "medium", "hard")
# Same rule as the web views: an escaped \$ is money, and "$...$" is math only if the
# opening $ is not followed by a space and the closing $ is not followed by a digit.
MATH_SPAN = re.compile(
    r"(?P<money>\\\$)"
    r"|\$\$(?P<display>.+?)\$\$"
    r"|\$(?!\s)(?P<inline>(?:\\.|[^$\\\n])*?(?:\\.|[^$\\\s]))\$(?!\d)",
    re.S,
)


def _anki_field(text: str) -> str:
    """HTML-escape a card side and convert $...$ math to Anki's MathJax delimiters."""
    parts, end = [], 0
    for match in MATH_SPAN.finditer(text):
        parts.append(html.escape(text[end:match.start()], quote=False))
        end = match.end()
        if match.group("money"):
            parts.append("$")
        elif match.group("display") is not None:
            body = match.group("display").strip().replace("\n", " ")
            parts.append("\\[" + html.escape(body, quote=False) + "\\]")
        else:
            parts.append("\\(" + html.escape(match.group("inline"), quote=False) + "\\)")
    parts.append(html.escape(text[end:], quote=False))
    return "".join(parts).replace("\t", " ").replace("\r", "").replace("\n", "<br>")


def _anki_tag(text: str) -> str:
    return re.sub(r"\s+", "_", text.strip())


@dataclass
class Flashcard:
    """Represents a single flashcard."""
    id: str
    question: str
    answer: str | list[str]
    type: str = "basic"        # "basic", "definition", "cloze", "list"
    topic: str = ""
    difficulty: str = "medium" # "easy", "medium", "hard"
    tags: list[str] = field(default_factory=list)
    source: str = ""
    location: str = ""

    @property
    def answer_text(self) -> str:
        """String representation of answer, formatting lists cleanly."""
        if isinstance(self.answer, list):
            return "\n".join(f"- {item}" for item in self.answer)
        return str(self.answer).strip()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "question": self.question,
            "answer": self.answer,
            "type": self.type,
            "topic": self.topic,
            "difficulty": self.difficulty,
            "tags": self.tags,
            "source": self.source,
            "location": self.location,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Flashcard:
        q = str(data.get("question", "")).strip()
        ans = data.get("answer", "")
        if isinstance(ans, list):
            ans = [str(item).strip() for item in ans if str(item).strip()]
        elif not isinstance(ans, str):
            ans = str(ans)

        card_type = str(data.get("type") or "basic").strip().lower()
        if card_type not in CARD_TYPES or (card_type == "cloze" and "__" not in q):
            card_type = "basic"
        difficulty = str(data.get("difficulty") or "medium").strip().lower()
        if difficulty not in DIFFICULTIES:
            difficulty = "medium"
        tags = data.get("tags") or []
        if isinstance(tags, str):
            tags = tags.split(",")
        elif not isinstance(tags, list):
            tags = []
        src = str(data.get("source", ""))
        card_id = data.get("id")
        if not card_id:
            key = _norm(q)
            card_id = hashlib.sha1(f"{src}|{key}".encode()).hexdigest()[:12]
        return cls(
            id=card_id,
            question=q,
            answer=ans,
            type=card_type,
            topic=str(data.get("topic") or ""),
            difficulty=difficulty,
            tags=[str(t).strip() for t in tags if str(t).strip()],
            source=src,
            location=str(data.get("location", "")),
        )


def latest_deck_path() -> Path:
    """Where the most recent deck is kept: FLASHCARD_OUTPUT, else ./flashcards.json."""
    return Path(os.environ.get("FLASHCARD_OUTPUT") or "flashcards.json").expanduser().resolve()


@dataclass
class FlashcardDeck:
    """A collection of generated flashcards with filtering and export helpers."""
    cards: list[Flashcard] = field(default_factory=list)
    model: str = ""
    generated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    sources: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)  # anything skipped or degraded

    def __len__(self) -> int:
        return len(self.cards)

    def __iter__(self) -> Iterator[Flashcard]:
        return iter(self.cards)

    def __getitem__(self, index: int) -> Flashcard:
        return self.cards[index]

    def add(self, card: Flashcard) -> None:
        self.cards.append(card)

    def extend(self, cards: Sequence[Flashcard]) -> None:
        self.cards.extend(cards)

    @property
    def topics(self) -> list[str]:
        return sorted(list({c.topic for c in self.cards if c.topic}))

    @property
    def difficulties(self) -> list[str]:
        return sorted(list({c.difficulty for c in self.cards if c.difficulty}))

    @property
    def types(self) -> list[str]:
        return sorted(list({c.type for c in self.cards if c.type}))

    @property
    def source_names(self) -> list[str]:
        return sorted(list({c.source for c in self.cards if c.source}))

    def filter(
        self,
        topic: str | None = None,
        difficulty: str | None = None,
        card_type: str | None = None,
        source: str | None = None,
        search: str | None = None,
    ) -> FlashcardDeck:
        """Return a new filtered FlashcardDeck."""
        filtered = self.cards
        if topic:
            filtered = [c for c in filtered if c.topic.lower() == topic.lower()]
        if difficulty:
            filtered = [c for c in filtered if c.difficulty.lower() == difficulty.lower()]
        if card_type:
            filtered = [c for c in filtered if c.type.lower() == card_type.lower()]
        if source:
            filtered = [c for c in filtered if c.source.lower() == source.lower()]
        if search:
            query = search.lower()
            filtered = [
                c for c in filtered
                if query in c.question.lower()
                or query in c.answer_text.lower()
                or query in c.topic.lower()
                or any(query in t.lower() for t in c.tags)
            ]
        return FlashcardDeck(
            cards=filtered,
            model=self.model,
            generated_at=self.generated_at,
            sources=self.sources,
            warnings=self.warnings,
        )

    def to_dict(self) -> dict[str, Any]:
        """Convert deck to dictionary matching standard format."""
        sources = self.sources or [
            {"file": src, "cards": sum(1 for c in self.cards if c.source == src)}
            for src in self.source_names
        ]
        return {
            "generated_at": self.generated_at,
            "model": self.model,
            "sources": sources,
            "total_cards": len(self.cards),
            "warnings": self.warnings,
            "flashcards": [c.to_dict() for c in self.cards],
        }

    def to_json(self, target: str | Path | None = None, indent: int = 2) -> str:
        """Export deck to JSON string, or write to file if target path provided."""
        text = json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)
        if target:
            Path(target).write_text(text, encoding="utf-8")
        return text

    def save_latest(self) -> Path | None:
        """
        Replace the latest-deck file with this deck. A failure is recorded as a
        warning, because losing a finished deck over it would be worse. An empty
        deck never replaces the previous one.
        """
        if not self.cards:
            return None
        path = latest_deck_path()
        temporary = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Write-then-rename: an interrupted write can never leave half a file.
            with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as handle:
                temporary = handle.name
                handle.write(self.to_json() + "\n")
            os.chmod(temporary, 0o644)
            os.replace(temporary, path)
        except OSError as e:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)
            self.warnings.append(f"Could not save {path.name}: {e}")
            return None
        return path

    def to_csv(self, target: str | Path | None = None) -> str:
        """Export deck to CSV format."""
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["ID", "Question", "Answer", "Type", "Topic", "Difficulty", "Tags", "Source", "Location"])
        for c in self.cards:
            writer.writerow([
                c.id,
                c.question,
                c.answer_text,
                c.type,
                c.topic,
                c.difficulty,
                ", ".join(c.tags),
                c.source,
                c.location,
            ])
        content = output.getvalue()
        if target:
            Path(target).write_text(content, encoding="utf-8")
        return content

    def to_anki_tsv(self, target: str | Path | None = None) -> str:
        """
        Export deck to tab-separated Anki format: Front \\t Back \\t Tags
        Easily importable into Anki desktop and AnkiMobile/AnkiDroid.
        """
        output = io.StringIO()
        for c in self.cards:
            # Anki tags are space separated, so spaces inside a tag become underscores.
            tags = " ".join(_anki_tag(t) for t in [c.topic, *c.tags] if t.strip())
            output.write(f"{_anki_field(c.question)}\t{_anki_field(c.answer_text)}\t{tags}\n")
        content = output.getvalue()
        if target:
            Path(target).write_text(content, encoding="utf-8")
        return content

    def to_markdown(self, target: str | Path | None = None) -> str:
        """Export deck as readable markdown document."""
        lines = [
            f"# Flashcard Deck ({len(self.cards)} cards)",
            f"- Generated at: {self.generated_at}",
            f"- Model: {self.model}",
            "",
        ]
        current_topic = None
        for i, c in enumerate(self.cards, start=1):
            if c.topic != current_topic:
                current_topic = c.topic
                lines.append(f"## {current_topic or 'General'}\n")
            lines.append(f"### Card {i}: {c.question}")
            lines.append(f"**Answer:** {c.answer_text}\n")
            meta = [f"Difficulty: *{c.difficulty}*", f"Type: *{c.type}*"]
            if c.tags:
                meta.append(f"Tags: `{'`, `'.join(c.tags)}`")
            if c.source:
                meta.append(f"Source: {c.source} ({c.location})")
            lines.append(" | ".join(meta))
            lines.append("\n---\n")
        content = "\n".join(lines)
        if target:
            Path(target).write_text(content, encoding="utf-8")
        return content

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FlashcardDeck:
        cards_raw = data.get("flashcards", [])
        cards = [Flashcard.from_dict(c) for c in cards_raw]
        return cls(
            cards=cards,
            model=str(data.get("model", "")),
            generated_at=str(data.get("generated_at", "")),
            sources=list(data.get("sources", [])),
            warnings=list(data.get("warnings", [])),
        )

    @classmethod
    def from_json(cls, source: str | Path) -> FlashcardDeck:
        """Load flashcards from a JSON string or file path."""
        if isinstance(source, str) and source.lstrip().startswith("{"):
            text = source
        else:
            text = Path(source).read_text(encoding="utf-8")
        data = json.loads(text)
        return cls.from_dict(data)
