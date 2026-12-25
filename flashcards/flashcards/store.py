"""
Keep a student's decks: uploaded files on disk, deck and card rows in Postgres.

Files go to ``flashcards/uploads/<student_id>/<deck_id>/<file_name>`` inside the engine folder.
The tables are ``student.flashcard_deck`` and ``student.flashcard`` (migrations/0019_flashcards.sql).
Nothing is ever hard-deleted: removing or replacing a deck sets ``invalid_at``.

Needs ``pip install "psycopg[binary]"`` and FLASHCARD_DATABASE_URL (or DATABASE_URL).
This module does no authentication: the caller must already know who the student is.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Sequence

from .models import Document, Flashcard, FlashcardDeck

# The engine folder (the one holding this package) and the name it has in stored paths.
ENGINE_DIR = Path(__file__).resolve().parent.parent
PATH_PREFIX = "flashcards/uploads"
MAX_NAME_BYTES = 200
# student_id and deck_id become folder names, so they may not hold separators or start with a dot.
_SAFE_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")


class StoreError(RuntimeError):
    """A deck could not be saved or read."""


def database_url(url: str | None = None) -> str:
    url = url or os.environ.get("FLASHCARD_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        raise StoreError("No database configured: set FLASHCARD_DATABASE_URL (or DATABASE_URL)")
    return url


def upload_root() -> Path:
    """FLASHCARD_UPLOAD_DIR, else uploads/ in the engine folder."""
    return Path(os.environ.get("FLASHCARD_UPLOAD_DIR") or ENGINE_DIR / "uploads").expanduser().resolve()


def resolve_local_path(local_path: str) -> Path:
    """Turn a stored ``flashcards/uploads/...`` path into the file on this machine."""
    root = upload_root()
    path = (root / local_path.removeprefix(PATH_PREFIX + "/")).resolve()
    if not local_path.startswith(PATH_PREFIX + "/") or not path.is_relative_to(root):
        raise StoreError(f"Not an upload path: {local_path!r}")
    return path


def _check_id(value: str, what: str) -> str:
    if not _SAFE_ID.fullmatch(value or ""):
        raise StoreError(f"Invalid {what} {value!r}: use letters, digits, '_', '-' and '.'")
    return value


def _safe_name(name: str) -> str:
    """The bare file name of an upload, safe to create on disk."""
    base = re.sub(r"[\x00-\x1f\x7f]", "", str(name).replace("\\", "/").rsplit("/", 1)[-1]).strip()
    if base in ("", ".", ".."):
        return "upload"
    if len(base.encode()) <= MAX_NAME_BYTES:
        return base
    suffix = Path(base).suffix
    if len(suffix.encode()) > 20:
        suffix = ""
    stem = base[: len(base) - len(suffix)].encode()[: MAX_NAME_BYTES - len(suffix.encode())]
    return stem.decode(errors="ignore") + suffix


def unique_names(names: Sequence[str]) -> list[str]:
    """
    Safe file names with repeats numbered ("notes (2).pdf"). Use them as document names before
    generating, so every card's source matches exactly one stored file.
    """
    taken: set[str] = set()
    result = []
    for name in map(_safe_name, names):
        candidate, n = name, 1
        while candidate.casefold() in taken:  # some filesystems ignore case
            n += 1
            path = Path(name)
            candidate = f"{path.stem} ({n}){path.suffix}"
        taken.add(candidate.casefold())
        result.append(candidate)
    return result


def rename_documents(docs: Sequence[Document], names: Sequence[str]) -> None:
    for doc, name in zip(docs, names):
        doc.name = name


@contextmanager
def _connect(url: str | None) -> Iterator[Any]:
    """One transaction: committed when the block ends, rolled back if it raises."""
    try:
        import psycopg
    except ImportError as e:
        raise StoreError('Saving to a database needs psycopg: pip install "psycopg[binary]"') from e
    try:
        with psycopg.connect(database_url(url)) as conn:
            yield conn
    except psycopg.Error as e:
        raise StoreError(f"Database error: {str(e).strip()}") from e


def _clean(value: str) -> str:
    return value.replace("\x00", "")  # Postgres text cannot hold NUL


def _json(value: Any):
    from psycopg.types.json import Jsonb

    def strip(item: Any) -> Any:
        if isinstance(item, str):
            return _clean(item)
        if isinstance(item, list):
            return [strip(i) for i in item]
        if isinstance(item, dict):
            return {k: strip(v) for k, v in item.items()}
        return item

    return Jsonb(strip(value))


def _require_student(conn: Any, student_id: str) -> None:
    row = conn.execute(
        "SELECT 1 FROM student.student WHERE student_id = %s AND invalid_at IS NULL", (student_id,)
    ).fetchone()
    if not row:
        raise StoreError(f"Unknown student {student_id!r}")


def check_ready(student_id: str, url: str | None = None, replaces: str | None = None) -> None:
    """Fail before spending money on generation if the deck could not be saved afterwards."""
    _check_id(student_id, "student_id")
    with _connect(url) as conn:
        if not conn.execute("SELECT to_regclass('student.flashcard') IS NOT NULL").fetchone()[0]:
            raise StoreError("The flashcard tables are missing: apply migrations/0019_flashcards.sql")
        _require_student(conn, student_id)
        if replaces and not conn.execute(
            "SELECT 1 FROM student.flashcard_deck "
            "WHERE deck_id = %s AND student_id = %s AND invalid_at IS NULL",
            (replaces, student_id),
        ).fetchone():
            raise StoreError(f"No current deck {replaces!r} for student {student_id!r} to replace")


def _invalidate(conn: Any, deck_id: str, student_id: str) -> bool:
    done = conn.execute(
        "UPDATE student.flashcard_deck SET invalid_at = now() "
        "WHERE deck_id = %s AND student_id = %s AND invalid_at IS NULL",
        (deck_id, student_id),
    ).rowcount
    if done:
        conn.execute(
            "UPDATE student.flashcard SET invalid_at = now() WHERE deck_id = %s AND invalid_at IS NULL",
            (deck_id,),
        )
    return bool(done)


def save_deck(
    deck: FlashcardDeck,
    student_id: str,
    files: Sequence[tuple[str, bytes]],
    *,
    title: str = "",
    course_code: str = "",
    topic_id: str = "",
    skill_id: str = "",
    deck_id: str | None = None,
    replaces: str | None = None,
    url: str | None = None,
) -> str:
    """
    Store the uploaded files and the deck, and return the deck_id.

    files: (name, content) for every upload. Names must be the document names used for generation
    (see unique_names), because that is how a card's source_file points at its file.
    replaces: a deck of the same student that this one regenerates. It is soft-deleted in the
    same transaction, so the old deck stays if saving the new one fails.
    """
    _check_id(student_id, "student_id")
    deck_id = _check_id(deck_id or str(uuid.uuid4()), "deck_id")
    if not deck.cards:
        raise StoreError("An empty deck is not saved")
    names = [name for name, _ in files]
    if names != unique_names(names):
        raise StoreError(f"File names must be safe and different from each other: {names}")
    unmatched = sorted({c.source for c in deck.cards if c.source} - set(names))
    if unmatched:
        raise StoreError(f"Cards cite files that were not provided: {', '.join(unmatched)}")

    folder = upload_root() / student_id / deck_id
    sources = [
        {
            "file_name": name,
            "local_path": f"{PATH_PREFIX}/{student_id}/{deck_id}/{name}",
            "file_sha256": hashlib.sha256(content).hexdigest(),
            "byte_size": len(content),
        }
        for name, content in files
    ]
    created = False
    try:
        with _connect(url) as conn:
            _require_student(conn, student_id)
            if replaces and not _invalidate(conn, replaces, student_id):
                raise StoreError(f"No current deck {replaces!r} for student {student_id!r} to replace")
            conn.execute(
                "INSERT INTO student.flashcard_deck (deck_id, student_id, title, course_code, topic_id, "
                "skill_id, model, sources, warnings, generated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (deck_id, student_id, _clean(title), _clean(course_code), _clean(topic_id),
                 _clean(skill_id), _clean(deck.model), _json(sources), _json(deck.warnings),
                 deck.generated_at),
            )
            with conn.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO student.flashcard (deck_id, card_id, student_id, position, question, "
                    "answer, answer_is_list, type, difficulty, topic, tags, source_file, location) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    [
                        (
                            deck_id, _clean(c.id), student_id, position, _clean(c.question),
                            _clean(json.dumps(c.answer, ensure_ascii=False)
                                   if isinstance(c.answer, list) else c.answer),
                            isinstance(c.answer, list), c.type, c.difficulty, _clean(c.topic),
                            _json(list(dict.fromkeys(c.tags))), _clean(c.source), _clean(c.location),
                        )
                        for position, c in enumerate(deck.cards)
                    ],
                )
            # Files are written before the commit, so a committed row never points at a missing file.
            try:
                folder.mkdir(parents=True, exist_ok=False)
                created = True
                for name, content in files:
                    (folder / name).write_bytes(content)
            except OSError as e:
                raise StoreError(f"Could not store the uploaded files: {e}") from e
    except BaseException:
        if created:
            shutil.rmtree(folder, ignore_errors=True)
        raise
    return deck_id


def load_deck(deck_id: str, student_id: str, url: str | None = None) -> FlashcardDeck:
    """Read back one of the student's current decks."""
    with _connect(url) as conn:
        row = conn.execute(
            "SELECT model, generated_at, sources, warnings FROM student.flashcard_deck "
            "WHERE deck_id = %s AND student_id = %s AND invalid_at IS NULL",
            (deck_id, student_id),
        ).fetchone()
        if not row:
            raise StoreError(f"No deck {deck_id!r} for student {student_id!r}")
        model, generated_at, sources, warnings = row
        rows = conn.execute(
            "SELECT card_id, question, answer, answer_is_list, type, difficulty, topic, tags, "
            "source_file, location FROM student.flashcard "
            "WHERE deck_id = %s AND invalid_at IS NULL ORDER BY position",
            (deck_id,),
        ).fetchall()
    # Built directly, not through from_dict, so what was edited in the database is returned as is.
    cards = [
        Flashcard(
            id=card_id, question=question, answer=json.loads(answer) if is_list else answer,
            type=kind, difficulty=difficulty, topic=topic, tags=tags, source=source, location=location,
        )
        for card_id, question, answer, is_list, kind, difficulty, topic, tags, source, location in rows
    ]
    return FlashcardDeck(
        cards=cards,
        model=model,
        generated_at=generated_at.isoformat(timespec="seconds"),
        sources=[
            {"file": s["file_name"], "cards": sum(c.source == s["file_name"] for c in cards)}
            for s in sources
        ],
        warnings=warnings,
    )


def list_decks(student_id: str, url: str | None = None) -> list[dict[str, Any]]:
    """The student's current decks, newest first."""
    columns = ("deck_id", "title", "course_code", "model", "generated_at", "total_cards")
    with _connect(url) as conn:
        rows = conn.execute(
            "SELECT d.deck_id, d.title, d.course_code, d.model, d.generated_at, "
            "(SELECT count(*) FROM student.flashcard c WHERE c.deck_id = d.deck_id AND c.invalid_at IS NULL) "
            "FROM student.flashcard_deck d WHERE d.student_id = %s AND d.invalid_at IS NULL "
            "ORDER BY d.generated_at DESC, d.deck_id",
            (student_id,),
        ).fetchall()
    return [dict(zip(columns, row)) for row in rows]


def delete_deck(deck_id: str, student_id: str, url: str | None = None) -> bool:
    """Soft-delete a deck and its cards. The uploaded files are kept. False if there was none."""
    with _connect(url) as conn:
        return _invalidate(conn, deck_id, student_id)
