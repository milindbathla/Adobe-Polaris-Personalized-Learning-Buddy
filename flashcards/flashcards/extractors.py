from __future__ import annotations

import base64
import io
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import BinaryIO

from .models import Document, Segment
from .ocr import PDF_LOCK, OCREngine, OCRError, OCRPage

TEXT_EXTS = {".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".tex", ".org", ".log"}
HTML_EXTS = {".html", ".htm"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
SUPPORTED_EXTS = TEXT_EXTS | HTML_EXTS | IMAGE_EXTS | {".pdf", ".docx", ".pptx"}

SCANNED_PAGE_THRESHOLD = 40     # fewer text characters than this: treat as a scan
IMAGE_COVERAGE_VISUAL = 0.12    # pictures covering this much of a page carry content
RENDER_DPI = 150
MAX_IMAGE_SIDE = 2200
MIN_EMBEDDED_SIDE = 150         # smaller embedded pictures are logos, bullets, icons
MAX_EMBEDDED_IMAGES = 60
LOW_CONFIDENCE = 0.85           # below this, local OCR is probably misreading handwriting
LAYOUT_NOISE = re.compile(r"<!--.*?-->|\*{0,2}==>.*?<==\*{0,2}", re.S)

MATH_FONT = re.compile(r"CMMI|CMSY|CMEX|MSBM|rsfs|Math|Symbol|euex|eufm", re.I)
BULLETS = set("•·◦∙▪▸▶►▷■□●○‣⁃–—-*")  # slide themes often draw these with math fonts
MIN_MATH_GLYPHS = 5
MATH_CHARS = re.compile(r"[∑∏∫∂∇√∞≈≠≤≥±∓×÷∈∉⊂⊆∪∩∀∃→⇒⇔∝θλμσφψωαβγδεΣΠΔΩ]")


def _warn(warnings: list[str], message: str) -> None:
    message = " ".join(message.split())  # provider errors span many lines of JSON
    if len(message) > 400:
        message = message[:400] + "..."
    warnings.append(message)
    print(f"  ! {message}", file=sys.stderr, flush=True)


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


# ---------------------------------------------------------------- images

def normalize_images(data: bytes, filename: str) -> list[tuple[bytes, str]]:
    """
    Make any picture safe for OCR and vision models: apply EXIF rotation (phone
    photos), flatten transparency, downscale huge images, and convert to PNG/JPEG.
    Returns one (bytes, mime) per frame, so multi-page TIFFs keep every page.
    """
    from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

    try:
        img = Image.open(io.BytesIO(data))
        is_tiff = img.format == "TIFF"
        is_photo = img.format in ("JPEG", "MPO", "WEBP")
        frames = []
        for frame in ImageSequence.Iterator(img):
            f = ImageOps.exif_transpose(frame.copy())
            if f.mode in ("RGBA", "LA") or "transparency" in f.info:
                f = f.convert("RGBA")
                background = Image.new("RGB", f.size, "white")
                background.paste(f, mask=f.getchannel("A"))
                f = background
            else:
                f = f.convert("RGB")
            f.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
            out = io.BytesIO()
            if is_photo:
                f.save(out, "JPEG", quality=92)
                frames.append((out.getvalue(), "image/jpeg"))
            else:
                f.save(out, "PNG")
                frames.append((out.getvalue(), "image/png"))
            if not is_tiff:  # animated GIF/WebP: the first frame is enough
                break
        return frames
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as e:
        raise ValueError(f"Could not read image '{filename}': {e}") from e


def _check_confidence(page: OCRPage, where: str, warnings: list[str]) -> None:
    if page.confidence < LOW_CONFIDENCE:
        _warn(warnings, f"{where}: hard to read (handwriting or a poor scan?). Check these cards, "
                        "or use the 'handwritten' option with a vision model")


def _image_segment(
    data: bytes, mime: str, label: str, ocr: OCREngine | None, warnings: list[str]
) -> Segment:
    """OCR one normalized image; keep the picture itself when text alone is not enough."""
    if ocr:
        key = ocr.cache_key(data, 0)
        page = ocr.cache_get(key)
        if page is None:
            try:
                ext = ".jpg" if mime == "image/jpeg" else ".png"
                page = ocr.parse(data, f"image{ext}", expected_pages=1)[0]
                ocr.cache_put(key, page)
            except OCRError as e:
                _warn(warnings, f"{label}: {ocr.label} failed ({e}); using the vision model instead")
        if page:
            _check_confidence(page, label, warnings)
        if (page and not ocr.always_attach and len(page.text) >= SCANNED_PAGE_THRESHOLD
                and page.figure_area < IMAGE_COVERAGE_VISUAL):
            return Segment(label=label, text=page.text)
        if page:
            return Segment(label=label, text=page.text, image_b64=_b64(data), image_mime=mime)
    return Segment(label=label, image_b64=_b64(data), image_mime=mime)


def extract_image_bytes(
    data: bytes, filename: str, ocr: OCREngine | None = None, warnings: list[str] | None = None
) -> list[Segment]:
    warnings = [] if warnings is None else warnings
    frames = normalize_images(data, filename)
    return [
        _image_segment(d, m, "image" if len(frames) == 1 else f"image page {i}", ocr, warnings)
        for i, (d, m) in enumerate(frames, start=1)
    ]


# ---------------------------------------------------------------- PDF

def _has_math(page, text: str) -> bool:
    if len(MATH_CHARS.findall(text)) >= 3:
        return True
    if not any(MATH_FONT.search(f[3]) for f in page.get_fonts()):
        return False
    glyphs = 0
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                if MATH_FONT.search(span["font"]):
                    glyphs += sum(1 for c in span["text"] if not c.isspace() and c not in BULLETS)
    return glyphs >= MIN_MATH_GLYPHS


def _has_ruled_table(page) -> bool:
    """Cheap check for several stacked horizontal rules (bordered or LaTeX-style tables)."""
    rows: set[int] = set()
    for drawing in page.get_cdrawings():
        x0, y0, x1, y1 = drawing["rect"]
        if x1 - x0 < 60:
            continue
        if y1 - y0 <= 2:
            rows.add(round(y0))
        elif y1 - y0 <= 60 and x1 - x0 < page.rect.width * 0.95:  # a cell box
            rows.update((round(y0), round(y1)))
    return len(rows) >= 3


def analyze_page(page) -> dict:
    """Decide what a PDF page needs, using only local (fast, offline) checks."""
    text = page.get_text("text").strip()
    page_area = abs(page.rect.width * page.rect.height) or 1.0
    coverage = 0.0
    for info in page.get_image_info():
        x0, y0, x1, y1 = info["bbox"]
        w = max(0.0, min(x1, page.rect.x1) - max(x0, page.rect.x0))
        h = max(0.0, min(y1, page.rect.y1) - max(y0, page.rect.y0))
        coverage += w * h / page_area
    coverage = min(coverage, 1.0)

    scanned = len(text) < SCANNED_PAGE_THRESHOLD
    drawings = len(page.get_drawings()) if len(text) < 200 else 0
    blank = not text and coverage == 0 and drawings == 0
    # Little text but pictures or lots of vector ink (e.g. handwriting exported from a tablet).
    handwritten = len(text) < 200 and drawings > 150
    bad_chars = sum(1 for c in text if c == "�" or "" <= c <= "" or (ord(c) < 32 and c not in "\n\t\r"))
    # "(cid:12)" is what fonts without a Unicode map often extract as.
    bad_chars += 6 * text.count("(cid:")
    garbled = bool(text) and bad_chars / len(text) > 0.02
    visual = not blank and (scanned or handwritten or garbled or coverage >= IMAGE_COVERAGE_VISUAL)

    needs_ocr = not blank and (
        visual or coverage >= 0.05 or _has_math(page, text) or _has_ruled_table(page)
    )
    return {
        "text": text,
        "blank": blank,
        "visual": visual,   # plain text extraction would lose content
        "needs_ocr": needs_ocr,
        "garbled": garbled,
    }


def _ocr_pdf_pages(
    pdf, source: bytes, indices: list[int], ocr: OCREngine, name: str, warnings: list[str],
    on_progress=None,
) -> dict[int, OCRPage]:
    """Recognize the selected pages in small parallel batches. Failed batches are skipped."""
    import pymupdf

    results: dict[int, OCRPage] = {}
    pending = []
    for i in indices:
        cached = ocr.cache_get(ocr.cache_key(source, i))
        if cached:
            results[i] = cached
        else:
            pending.append(i)

    # Build the sub-PDFs up front: PyMuPDF documents must not be shared between threads.
    batches = []
    for start in range(0, len(pending), ocr.batch_pages):
        batch = pending[start : start + ocr.batch_pages]
        with PDF_LOCK:
            sub = pymupdf.open()
            for i in batch:
                sub.insert_pdf(pdf, from_page=i, to_page=i)
            batches.append((batch, sub.tobytes(garbage=3, deflate=True)))
            sub.close()

    def report(message: str) -> None:
        print(f"  {message}", file=sys.stderr, flush=True)
        if on_progress:
            on_progress(message)

    if batches:
        report(f"{ocr.label}: reading {len(pending)} page(s) of {name}...")

    def run(item):
        batch, payload = item
        try:
            return batch, ocr.parse(payload, "pages.pdf", expected_pages=len(batch)), None
        except OCRError as e:
            return batch, None, e

    done = 0
    with ThreadPoolExecutor(max_workers=ocr.workers) as pool:
        for batch, pages, error in pool.map(run, batches):
            done += len(batch)
            if error and error.fatal:
                prefix = f"{name}: {ocr.label} is unavailable"
                if not any(w.startswith(prefix) for w in warnings):
                    _warn(warnings, f"{prefix} ({error}); used local extraction")
            elif error:
                pages_str = ", ".join(str(i + 1) for i in batch)
                _warn(warnings, f"{name}: {ocr.label} failed on page(s) {pages_str} ({error}); used local extraction")
            else:
                for i, page in zip(batch, pages):
                    results[i] = page
                    ocr.cache_put(ocr.cache_key(source, i), page)
            report(f"{ocr.label}: {done}/{len(pending)} page(s) of {name}")
    return results


def _layout_markdown(pdf, indices: list[int]) -> dict[int, str]:
    """
    Layout-aware Markdown (headings, reading order, tables) for pages with a real
    text layer, using PyMuPDF4LLM when installed. Set FLASHCARD_LAYOUT=off to skip
    it: plain extraction is far faster on long documents.
    """
    if not indices or os.environ.get("FLASHCARD_LAYOUT", "on").lower() == "off":
        return {}
    try:
        import pymupdf4llm

        with PDF_LOCK:
            chunks = pymupdf4llm.to_markdown(
                pdf, pages=indices, page_chunks=True, use_ocr=False, show_progress=False
            )
    except ImportError:
        return {}
    except Exception as e:  # it is only an enhancement: plain text still works
        print(f"  ! layout analysis failed ({e}); using plain text", file=sys.stderr)
        return {}
    out = {}
    for i, chunk in zip(indices, chunks):
        text = LAYOUT_NOISE.sub("", chunk.get("text", "")).replace("<br>", "\n")
        out[i] = re.sub(r"\n{3,}", "\n\n", text).strip()
    return out


def _words(text: str) -> int:
    return sum(1 for c in text if c.isalnum())


def extract_pdf_from_stream(
    stream_or_path: Path | bytes | BinaryIO,
    name: str,
    ocr: OCREngine | None = None,
    warnings: list[str] | None = None,
    on_progress=None,
) -> list[Segment]:
    import pymupdf

    warnings = [] if warnings is None else warnings
    if isinstance(stream_or_path, (bytes, bytearray)):
        source = bytes(stream_or_path)
    elif hasattr(stream_or_path, "read"):
        source = stream_or_path.read()
    else:
        source = Path(stream_or_path).read_bytes()

    segments = []
    with pymupdf.open(stream=source, filetype="pdf") as pdf:
        if pdf.needs_pass:
            raise ValueError(f"'{name}' is password protected; remove the password first")
        with PDF_LOCK:
            info = [analyze_page(page) for page in pdf]

        recognized: dict[int, OCRPage] = {}
        if ocr:
            wanted = [
                i for i, a in enumerate(info)
                if not a["blank"] and (
                    # An engine that cannot read equations would damage a good text layer.
                    a["visual"] if not ocr.reads_math else (ocr.mode == "always" or a["needs_ocr"])
                )
            ]
            recognized = _ocr_pdf_pages(pdf, source, wanted, ocr, name, warnings, on_progress)

        layout = _layout_markdown(pdf, [
            i for i, a in enumerate(info)
            if not (a["blank"] or a["garbled"] or len(a["text"]) < SCANNED_PAGE_THRESHOLD)
            and not (i in recognized and recognized[i].text)
        ])

        for i in range(len(pdf)):
            a = info[i]
            if a["blank"]:
                continue
            result = recognized.get(i)
            if result:
                _check_confidence(result, f"{name} page {i + 1}", warnings)
            if result and result.text:
                text = result.text
                # A result far shorter than a healthy text layer means something was missed.
                if not a["garbled"] and len(text) < 0.5 * len(a["text"]):
                    text = f"{text}\n\n[PDF text layer]\n{a['text']}"
                attach = (ocr.always_attach and a["visual"]) or result.figure_area >= IMAGE_COVERAGE_VISUAL or (
                    a["visual"] and len(result.text) < SCANNED_PAGE_THRESHOLD
                )
            else:
                text, attach = a["text"], a["visual"]
                # Prefer the layout version only if it kept essentially all the content.
                if _words(layout.get(i, "")) >= 0.9 * _words(text):
                    text = layout.get(i, text)
            seg = Segment(label=f"page {i + 1}", text=text)
            if attach:
                with PDF_LOCK:
                    page = pdf[i]
                    scale = min(RENDER_DPI / 72, MAX_IMAGE_SIDE / max(page.rect.width, page.rect.height))
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale))
                    seg.image_b64 = _b64(pix.tobytes("jpg", jpg_quality=88))
                seg.image_mime = "image/jpeg"
            segments.append(seg)
    return segments


# ---------------------------------------------------------------- Office, HTML

def _embedded_image_segments(
    blobs: list[tuple[str, bytes]], ocr: OCREngine | None, warnings: list[str]
) -> dict[int, list[Segment]]:
    """Turn pictures embedded in DOCX/PPTX files into segments, keyed by position in `blobs`."""
    from PIL import Image

    out: dict[int, list[Segment]] = {}
    seen: set[bytes] = set()
    used = skipped = 0
    for pos, (label, blob) in enumerate(blobs):
        if blob in seen:
            continue
        seen.add(blob)
        try:
            with Image.open(io.BytesIO(blob)) as im:
                if min(im.size) < MIN_EMBEDDED_SIDE:
                    continue
            frames = normalize_images(blob, label)
        except Exception:
            skipped += 1  # e.g. EMF/WMF vector art, which Pillow cannot rasterize
            continue
        if used >= MAX_EMBEDDED_IMAGES:
            skipped += 1
            continue
        used += 1
        out[pos] = [_image_segment(d, m, label, ocr, warnings) for d, m in frames[:1]]
    if skipped:
        _warn(warnings, f"{skipped} embedded picture(s) could not be processed and were skipped")
    return out


def extract_docx_from_stream(
    stream_or_path: Path | bytes | BinaryIO,
    ocr: OCREngine | None = None,
    warnings: list[str] | None = None,
) -> list[Segment]:
    import docx
    from docx.oxml.ns import qn
    from docx.table import Table

    warnings = [] if warnings is None else warnings
    source = io.BytesIO(stream_or_path) if isinstance(stream_or_path, (bytes, bytearray)) else stream_or_path
    d = docx.Document(source)
    parts: list[str] = []
    blobs: list[tuple[str, bytes]] = []
    table_no = 0

    # Walk the body in order so tables stay next to the text that explains them.
    for block in d.iter_inner_content():
        if isinstance(block, Table):
            table_no += 1
            rows = [" | ".join(c.text.strip() for c in row.cells) for row in block.rows]
            parts.append(f"[Table {table_no}]\n" + "\n".join(rows))
        else:
            t = block.text.strip()
            if t:
                style = (block.style.name or "").lower() if block.style is not None else ""
                if style.startswith("heading"):
                    level = re.sub(r"\D", "", style) or "1"
                    t = "#" * int(level) + " " + t
                elif "list" in style:
                    t = "- " + t
                parts.append(t)
        for blip in block._element.iter(qn("a:blip")):
            rid = blip.get(qn("r:embed"))
            if rid and rid in d.part.related_parts:
                blobs.append((f"picture {len(blobs) + 1}", d.part.related_parts[rid].blob))

    segments = [Segment(label="document", text="\n".join(parts))]
    for found in _embedded_image_segments(blobs, ocr, warnings).values():
        segments.extend(found)
    return segments


def _walk_shapes(shapes):
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _walk_shapes(shape.shapes)
        else:
            yield shape


def extract_pptx_from_stream(
    stream_or_path: Path | bytes | BinaryIO,
    ocr: OCREngine | None = None,
    warnings: list[str] | None = None,
) -> list[Segment]:
    from pptx import Presentation

    warnings = [] if warnings is None else warnings
    source = io.BytesIO(stream_or_path) if isinstance(stream_or_path, (bytes, bytearray)) else stream_or_path
    prs = Presentation(source)
    slides: list[tuple[int, str]] = []
    blobs: list[tuple[str, bytes]] = []
    blob_slides: list[int] = []
    for i, slide in enumerate(prs.slides, start=1):
        lines = []
        for shape in _walk_shapes(slide.shapes):
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    t = para.text.strip()
                    if t:
                        lines.append(t)
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    lines.append(" | ".join(c.text.strip() for c in row.cells))
            try:
                blobs.append((f"slide {i}", shape.image.blob))
                blob_slides.append(i)
            except (AttributeError, ValueError, KeyError):
                pass  # not an embedded picture
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines.append(f"[Speaker notes] {notes}")
        slides.append((i, "\n".join(lines)))

    pictures: dict[int, list[Segment]] = {}
    for pos, found in _embedded_image_segments(blobs, ocr, warnings).items():
        pictures.setdefault(blob_slides[pos], []).extend(found)

    segments = []
    for i, text in slides:
        if text:
            segments.append(Segment(label=f"slide {i}", text=text))
        segments.extend(pictures.get(i, []))
    return segments


def extract_html_from_text(html_text: str) -> list[Segment]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html_text, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = re.sub(r"\n{3,}", "\n\n", soup.get_text("\n")).strip()
    return [Segment(label="document", text=text)]


# ---------------------------------------------------------------- entry points

def _decode_text(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):  # Windows "Unicode" text files
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


def extract_from_bytes(
    data: bytes, filename: str, ocr: OCREngine | None = None, on_progress=None
) -> Document:
    """Extract content from in-memory bytes and a given filename."""
    ext = Path(filename).suffix.lower()
    warnings: list[str] = []
    if ext == ".pdf":
        segs = extract_pdf_from_stream(data, filename, ocr, warnings, on_progress)
    elif ext == ".docx":
        segs = extract_docx_from_stream(data, ocr, warnings)
    elif ext == ".pptx":
        segs = extract_pptx_from_stream(data, ocr, warnings)
    elif ext in HTML_EXTS:
        segs = extract_html_from_text(_decode_text(data))
    elif ext in IMAGE_EXTS:
        segs = extract_image_bytes(data, filename, ocr, warnings)
    elif ext in TEXT_EXTS or not ext:
        segs = [Segment(label="document", text=_decode_text(data).strip())]
    else:
        try:
            if b"\x00" in data:
                raise ValueError(f"Unsupported file type '{ext}'")
            segs = [Segment(label="document", text=data.decode("utf-8").strip())]
        except UnicodeDecodeError:
            raise ValueError(f"Unsupported file type '{ext}'")

    valid_segs = [s for s in segs if s.text or s.image_b64]
    return Document(name=filename, segments=valid_segs, warnings=warnings)


def extract_from_file(path: str | Path, ocr: OCREngine | None = None) -> Document:
    """Extract segments and content from a given file path."""
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"File not found: {p}")
    doc = extract_from_bytes(p.read_bytes(), p.name, ocr)
    doc.source_path = p
    return doc


def extract_from_text(text: str, name: str = "notes.txt") -> Document:
    """Create a Document from raw notes text."""
    clean = text.strip()
    segs = [Segment(label="document", text=clean)] if clean else []
    return Document(name=name, segments=segs)
