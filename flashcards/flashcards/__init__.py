"""
Flashcards: Turn notes, slides, documents, and images into high-quality flashcard decks.
"""

from __future__ import annotations

import os
from typing import Sequence

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # no price list download

from .chunker import chunk_document, chunk_documents
from .exporters import export_deck_to_html
from .extractors import extract_from_bytes, extract_from_file, extract_from_text
from .generator import FlashcardGenerator
from .models import Chunk, Document, Flashcard, FlashcardDeck, Segment

__version__ = "0.1.0"
__all__ = [
    "Flashcard",
    "FlashcardDeck",
    "Document",
    "Segment",
    "Chunk",
    "FlashcardGenerator",
    "extract_from_file",
    "extract_from_bytes",
    "extract_from_text",
    "chunk_document",
    "chunk_documents",
    "export_deck_to_html",
    "create_flashcards",
]


def create_flashcards(
    notes: str | bytes | Sequence[str],
    model: str | None = None,
    api_key: str | None = None,
    instructions: str | None = None,
    **kwargs,
) -> FlashcardDeck:
    """
    Convenience function to generate flashcards in one line.

    Example:
        import flashcards

        deck = flashcards.create_flashcards("lecture.pdf", model="gemini/gemma-4-26b-a4b-it")
        deck.to_json("flashcards.json")
    """
    gen = FlashcardGenerator(
        model=model,
        api_key=api_key,
        instructions=instructions,
        **kwargs,
    )
    return gen.generate(notes)
