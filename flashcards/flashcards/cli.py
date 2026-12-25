from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import store
from .chunker import DEFAULT_CHUNK_CHARS
from .extractors import extract_from_file
from .generator import DEFAULT_MODEL, FlashcardGenerator, GenerationError, load_env, log
from .models import Document, latest_deck_path
from .ocr import ENGINES, OCR_MODES, create_engine


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="flashcards",
        description="Convert notes (PDF, DOCX, PPTX, TXT, MD, HTML, images) into flashcards.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    subparsers = parser.add_subparsers(dest="command", help="Sub-commands")

    # Command: generate (also default fallback if files passed directly)
    gen_p = subparsers.add_parser("generate", help="Generate flashcards from input files")
    _add_generate_args(gen_p)

    # Command: ui
    ui_p = subparsers.add_parser("ui", help="Launch interactive Web UI")
    ui_p.add_argument("--host", default="127.0.0.1", help="Host interface to bind (default: 127.0.0.1)")
    ui_p.add_argument("--port", type=int, default=8000, help="Port to bind (default: 8000)")
    ui_p.add_argument("--framework", choices=["fastapi", "streamlit"], default="fastapi", help="UI engine (fastapi or streamlit)")
    ui_p.add_argument("--no-browser", action="store_true", help="Do not automatically open browser")

    # Command: extract
    ext_p = subparsers.add_parser("extract", help="Extract and inspect text from notes without calling LLM")
    ext_p.add_argument("files", nargs="+", help="Files to inspect")
    _add_ocr_args(ext_p)

    return parser


def _add_ocr_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--ocr", choices=ENGINES,
        help="How to read scans and pictures. local: RapidOCR on this computer (printed text); "
             "vision: a vision LLM (handwriting, equations, diagrams); mistral; oxr; off. "
             "Default: env FLASHCARD_OCR, else oxr if configured, else local if installed",
    )
    p.add_argument(
        "--handwritten", action="store_true",
        help="For handwritten or equation-heavy notes: read every page with a vision model "
             "(or with --ocr mistral/oxr)",
    )
    p.add_argument("--vision-model", help="Model for --ocr vision (default: env FLASHCARD_VISION_MODEL, else the card model)")
    p.add_argument(
        "--oxr", metavar="off|free|URL",
        help="OXR recognition: 'free' uploads pages to SoMark's hosted API (they may use them to "
             "improve their model), or give your own server URL. Default: env FLASHCARD_OXR, else off",
    )
    p.add_argument(
        "--ocr-mode", choices=OCR_MODES,
        help="auto: only read pages that need it (default); always: send every page",
    )


def _add_generate_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("files", nargs="+", help="One or more notes files (PDF, DOCX, PPTX, TXT, MD, images, etc.)")
    p.add_argument("-o", "--output", help="Also write the deck here in --format ('-' for stdout). flashcards.json is always updated")
    p.add_argument("-m", "--model", help=f"LLM model string (default: env FLASHCARD_MODEL, else {DEFAULT_MODEL})")
    p.add_argument("--chunk-chars", type=int, default=DEFAULT_CHUNK_CHARS, help=f"Max characters per LLM request (default: {DEFAULT_CHUNK_CHARS})")
    p.add_argument("--max-tokens", type=int, default=16000, help="Max tokens per LLM request (default: 16000)")
    p.add_argument("--workers", type=int, default=4, help="Parallel worker threads (default: 4)")
    p.add_argument("--retries", type=int, default=2, help="Retries when model returns invalid JSON (default: 2)")
    p.add_argument("--instructions", help='Extra guidance, e.g. "focus on equations" or "make cards in Spanish"')
    p.add_argument("--split", action="store_true", help="Also write one <name>.flashcards.json per input file")
    p.add_argument("--format", choices=["json", "csv", "anki", "html", "md"], default="json", help="Output export format (default: json)")
    p.add_argument("--extract-only", action="store_true", help="Only print extracted text without LLM calls")
    p.add_argument("--review", action="store_true", help="Second pass that checks cards against the notes (about 2x LLM cost)")
    _add_ocr_args(p)
    db = p.add_argument_group("database (needs FLASHCARD_DATABASE_URL or DATABASE_URL)")
    db.add_argument("--student-id", help="Also save the deck and the input files for this student")
    db.add_argument("--title", default="", help="Deck title")
    db.add_argument("--course-code", default="", help="Course the deck belongs to")
    db.add_argument("--topic-id", default="", help="Knowledge-base topic_id for the deck")
    db.add_argument("--skill-id", default="", help="Knowledge-base skill_id for the deck")
    db.add_argument("--replaces", metavar="DECK_ID", help="Deck this one regenerates; it is soft-deleted")


def handle_extract(args: argparse.Namespace) -> int:
    ocr = create_engine(
        args.ocr, oxr=args.oxr, mode=args.ocr_mode, handwritten=args.handwritten,
        vision_model=args.vision_model, model=getattr(args, "model", None),
    )
    files = args.files
    status = 0
    for f in files:
        p = Path(f).expanduser()
        if not p.is_file():
            log(f"✗ {f}: file not found")
            status = 1
            continue
        try:
            doc = extract_from_file(p, ocr=ocr)
            print(f"===== {doc.name} =====")
            for s in doc.segments:
                print(f"--- {s.label}{' [image]' if s.image_b64 else ''} ---\n{s.text}\n")
        except Exception as e:
            log(f"✗ {p.name}: {e}")
            status = 1
    return status


def handle_ui(host: str, port: int, framework: str, no_browser: bool) -> int:
    if framework == "streamlit":
        import subprocess
        streamlit_app = Path(__file__).parent / "web" / "streamlit_app.py"
        cmd = [sys.executable, "-m", "streamlit", "run", str(streamlit_app), "--server.port", str(port), "--server.address", host]
        if no_browser:
            cmd.extend(["--server.headless", "true"])
        print(f"Starting Streamlit UI on http://{host}:{port}")
        return subprocess.call(cmd)
    else:
        import uvicorn
        from .web.app import app
        import webbrowser
        if not no_browser:
            import threading
            threading.Timer(1.0, lambda: webbrowser.open(f"http://{host}:{port}")).start()
        print(f"Starting Flashcards Web UI on http://{host}:{port}")
        uvicorn.run(app, host=host, port=port)
        return 0


def handle_generate(args: argparse.Namespace) -> int:
    if args.extract_only:
        return handle_extract(args)

    if args.student_id:
        try:
            store.check_ready(args.student_id, replaces=args.replaces)
        except store.StoreError as e:
            log(f"✗ {e}")
            return 1
    elif args.replaces or args.title or args.course_code or args.topic_id or args.skill_id:
        log("✗ --title, --course-code, --topic-id, --skill-id and --replaces need --student-id")
        return 1

    generator = FlashcardGenerator(
        model=args.model,
        chunk_chars=args.chunk_chars,
        max_tokens=args.max_tokens,
        workers=args.workers,
        retries=args.retries,
        instructions=args.instructions,
        oxr=args.oxr,
        ocr_mode=args.ocr_mode,
        ocr_engine=args.ocr,
        handwritten=args.handwritten,
        vision_model=args.vision_model,
        review=args.review,
        save_latest=False,  # saved below, so the result can be reported
    )
    docs: list[Document] = []
    paths = [Path(f).expanduser() for f in args.files]
    # Stored files need different names, and cards must cite the stored name.
    names = iter(store.unique_names([p.name for p in paths if p.is_file()]) if args.student_id else [])
    uploads: list[tuple[str, bytes]] = []
    for f, path in zip(args.files, paths):
        if not path.is_file():
            log(f"✗ {f}: file not found, skipping")
            continue
        stored_name = next(names, None)
        try:
            if stored_name:
                uploads.append((stored_name, path.read_bytes()))
            doc = extract_from_file(path, ocr=generator.ocr)
            if stored_name:
                store.rename_documents([doc], [stored_name])
        except Exception as e:
            log(f"✗ {path.name}: {e}")
            continue

        n_img = doc.image_count
        n_chr = doc.total_characters
        if not doc.segments:
            log(f"✗ {path.name}: no extractable content found")
            continue
        log(f"✓ {path.name}: {n_chr:,} chars" + (f", {n_img} image page(s)" if n_img else ""))
        docs.append(doc)

    if not docs:
        log("No readable input files.")
        return 1

    try:
        deck = generator.generate_from_documents(docs)
    except GenerationError as e:
        log(f"✗ {e}")
        return 1

    # Output formatting
    fmt = getattr(args, "format", "json")
    if fmt == "csv":
        content = deck.to_csv()
    elif fmt == "anki":
        content = deck.to_anki_tsv()
    elif fmt == "html":
        from .exporters import export_deck_to_html
        content = export_deck_to_html(deck)
    elif fmt == "md":
        content = deck.to_markdown()
    else:
        content = deck.to_json(indent=2)

    # flashcards.json always holds the latest deck, and is always JSON.
    latest = deck.save_latest()
    output = args.output
    if not output and fmt != "json":
        extension = {"anki": "tsv"}.get(fmt, fmt)
        output = f"flashcards.{extension}"

    if output == "-":
        print(content)
    elif output and Path(output).expanduser().resolve() != latest_deck_path():
        Path(output).expanduser().write_text(content, encoding="utf-8")
        log(f"\n✓ Wrote {len(deck)} flashcards to {output}")
    elif output and fmt != "json":
        log(f"✗ Not writing {fmt} over {output}: that file keeps the JSON deck")
    if latest:
        log(f"✓ Updated {latest} ({len(deck)} flashcards)")
    elif not deck.cards:
        log("No cards were made, so flashcards.json was left unchanged")
    if deck.warnings:
        log(f"\n{len(deck.warnings)} warning(s), some content may be missing:")
        for w in deck.warnings:
            log(f"  - {w}")

    status = 0
    if args.student_id:
        try:
            deck_id = store.save_deck(
                deck, args.student_id, uploads, title=args.title, course_code=args.course_code,
                topic_id=args.topic_id, skill_id=args.skill_id, replaces=args.replaces,
            )
            log(f"✓ Saved to the database as deck {deck_id}")
        except store.StoreError as e:
            log(f"✗ Not saved to the database: {e}")
            status = 1

    if args.split:
        out_dir = Path(args.output).parent if args.output not in (None, "-") else Path.cwd()
        stems = [Path(d.name).stem for d in docs]
        for d in docs:
            sub_deck = deck.filter(source=d.name)
            stem = Path(d.name).stem
            out_path = out_dir / f"{d.name if stems.count(stem) > 1 else stem}.flashcards.json"
            sub_deck.to_json(out_path)
            log(f"  ↳ {out_path}")

    return status


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    argv = argv if argv is not None else sys.argv[1:]

    # Check if first arg is a subcommand or not
    if not argv:
        parser.print_help()
        return 0

    if argv[0] not in {"generate", "ui", "extract", "-h", "--help"}:
        # Backwards compatible: if user didn't specify a subcommand, assume 'generate'
        # e.g.: python run.py file1.pdf -o cards.json
        argv = ["generate"] + argv

    args = parser.parse_args(argv)
    load_env()

    if args.command == "extract":
        try:
            return handle_extract(args)
        except ValueError as e:
            log(f"✗ {e}")
            return 1
    elif args.command == "ui":
        return handle_ui(args.host, args.port, args.framework, args.no_browser)
    elif args.command == "generate":
        try:
            return handle_generate(args)
        except ValueError as e:
            log(f"✗ {e}")
            return 1
    else:
        parser.print_help()
        return 0


if __name__ == "__main__":
    sys.exit(main())
