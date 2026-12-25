from __future__ import annotations

import re
from typing import Sequence

from .models import Chunk, Document, Segment

# Fewer images per request reads scans more accurately and fits stricter provider limits.
MAX_IMAGES_PER_REQUEST = 4
# Smaller requests gave noticeably more complete decks in testing.
DEFAULT_CHUNK_CHARS = 3000
IMAGE_COST_CHARS = 1500
HEADING = re.compile(r"^#{1,6}\s+(.+)$", re.M)


def split_long_text(text: str, max_chars: int) -> list[str]:
    """Split on paragraph, line, sentence, then word boundaries so no piece exceeds max_chars."""
    if len(text) <= max_chars:
        return [text]
    pieces, buf = [], ""
    for para in re.split(r"(\n\s*\n)", text):
        if len(buf) + len(para) <= max_chars:
            buf += para
            continue
        if buf.strip():
            pieces.append(buf)
        buf = ""
        while len(para) > max_chars:  # single giant paragraph
            cut = max_chars
            for sep in ("\n", ". ", " "):
                found = para.rfind(sep, 0, max_chars)
                if found > max_chars // 2:
                    cut = found + (1 if sep == ". " else 0)
                    break
            pieces.append(para[:cut])
            para = para[cut:]
        buf = para
    if buf.strip():
        pieces.append(buf)
    return pieces


def chunk_document(
    doc: Document,
    max_chars: int = DEFAULT_CHUNK_CHARS,
    max_images_per_request: int = MAX_IMAGES_PER_REQUEST,
) -> list[Chunk]:
    """Split a Document into bounded Chunks suitable for LLM requests."""
    if max_chars < 1 or max_images_per_request < 1:
        raise ValueError("max_chars and max_images_per_request must be positive")
    chunks: list[Chunk] = []
    labels: list[str] = []
    texts: list[str] = []
    images: list[Segment] = []
    size = 0
    heading = ""          # most recent heading seen so far
    chunk_context = ""    # heading in force where the current chunk starts

    def flush() -> None:
        nonlocal labels, texts, images, size
        if texts or images:
            loc = labels[0] if labels[0] == labels[-1] else f"{labels[0]} – {labels[-1]}"
            chunks.append(Chunk(
                source=doc.name, location=loc, text="\n\n".join(texts), images=list(images),
                labels=list(dict.fromkeys(labels)), context=chunk_context,
            ))
        labels, texts, images, size = [], [], [], 0

    for seg in doc.segments:
        pieces = split_long_text(seg.text, max_chars) if seg.text else [""]
        for n, piece in enumerate(pieces):
            # A segment's image travels with its first piece.
            has_image = n == 0 and bool(seg.image_b64)
            cost = len(piece) + (IMAGE_COST_CHARS if has_image else 0)
            if (texts or images) and (
                size + cost > max_chars or (has_image and len(images) >= max_images_per_request)
            ):
                flush()
            if not labels:
                chunk_context = heading
            labels.append(seg.label)
            if piece:
                texts.append(f"[{seg.label}]\n{piece}")
                found = HEADING.findall(piece)
                if found:
                    heading = found[-1].strip()[:200]
            if has_image:
                images.append(seg)
            size += cost
    flush()
    return chunks


def chunk_documents(
    docs: Sequence[Document],
    max_chars: int = DEFAULT_CHUNK_CHARS,
    max_images_per_request: int = MAX_IMAGES_PER_REQUEST,
) -> list[Chunk]:
    """Chunk multiple documents into a flat list of Chunks."""
    all_chunks: list[Chunk] = []
    for doc in docs:
        all_chunks.extend(chunk_document(doc, max_chars=max_chars, max_images_per_request=max_images_per_request))
    return all_chunks
