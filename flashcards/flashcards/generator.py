from __future__ import annotations

import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

from .chunker import DEFAULT_CHUNK_CHARS, chunk_documents, split_long_text
from .extractors import SUPPORTED_EXTS, extract_from_bytes, extract_from_file, extract_from_text
from .models import Chunk, Document, Flashcard, FlashcardDeck, _norm
from .ocr import create_engine, model_sees_images
from .quality import REVIEW_PROMPT, card_problem
from .ratelimit import call_with_rate_limit
from .prompts import build_messages

DEFAULT_MODEL = "openrouter/openai/gpt-5.4"  # card writing (D136); used when FLASHCARD_MODEL and LLM_MODEL are unset


class GenerationError(RuntimeError):
    """No flashcards could be generated."""


def load_env() -> None:
    """The repository's root .env when flashcards runs inside the repository (envfile.py, D53); run on its own,
    the nearest .env from the working directory (python-dotenv, if installed). A variable already set wins."""
    repo = Path(__file__).resolve().parents[2]
    if (repo / "envfile.py").is_file():
        if str(repo) not in sys.path:
            sys.path.append(str(repo))
        import envfile
        envfile.load()
        return
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # no outbound call from LiteLLM itself
    os.environ.setdefault("LITELLM_TELEMETRY", "False")
    try:
        from dotenv import find_dotenv, load_dotenv
    except ImportError:
        return
    load_dotenv(find_dotenv(usecwd=True))


def default_model() -> str:
    """FLASHCARD_MODEL, else the repository's shared LLM_MODEL, else the model the cards were tuned on."""
    return os.environ.get("FLASHCARD_MODEL") or os.environ.get("LLM_MODEL") or DEFAULT_MODEL


def default_api_key(model: str) -> str | None:
    """The shared LLM_API_KEY when the model is the shared LLM_MODEL. Another provider's model (FLASHCARD_MODEL set
    to e.g. anthropic/...) uses that provider's own key variable, which LiteLLM reads itself."""
    return os.environ.get("LLM_API_KEY") or None if model == os.environ.get("LLM_MODEL") else None


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# LaTeX commands that start like a JSON escape (\n, \t, \r), so they need special care.
_LATEX_AMBIGUOUS = {
    "nabla", "ne", "neq", "neg", "ni", "not", "notin", "nu", "nonumber",
    "tan", "tanh", "tau", "text", "textbf", "textit", "textrm", "tfrac", "therefore",
    "theta", "tilde", "times", "to", "top", "triangle",
    "rangle", "rceil", "rfloor", "rho", "right", "rightarrow",
}
_ESCAPE = re.compile(r'\\(\\|"|/|u[0-9a-fA-F]{4}|[A-Za-z]+|.|$)', re.S)


def _repair_backslashes(raw: str) -> str:
    """
    Models often write LaTeX with single backslashes inside JSON. Left alone,
    "\frac" silently decodes to a form feed and "\alpha" fails to parse.
    """
    def fix(m: re.Match) -> str:
        body = m.group(1)
        if body in ("\\", '"', "/") or (len(body) == 5 and body[0] == "u"):
            return m.group(0)
        if body in ("n", "t", "r", "b", "f"):
            return m.group(0)
        # \n, \t, \r followed by ordinary words are real whitespace escapes.
        if body[:1] in ("n", "t", "r") and body not in _LATEX_AMBIGUOUS:
            return m.group(0)
        return "\\\\" + body

    return _ESCAPE.sub(fix, raw)


def _salvage_cards(raw: str) -> list[dict]:
    """Recover every complete card object from truncated or slightly broken JSON."""
    decoder = json.JSONDecoder(strict=False)
    cards, i = [], raw.find("[") + 1
    while 0 < i < len(raw):
        start = raw.find("{", i)
        if start < 0:
            break
        try:
            obj, i = decoder.raw_decode(raw, start)
        except json.JSONDecodeError:
            i = start + 1
            continue
        if isinstance(obj, dict) and "question" in obj:
            cards.append(obj)
    return cards


def _valid_cards(data: list) -> list[dict]:
    return [c for c in data if isinstance(c, dict) and c.get("question") and c.get("answer") not in (None, "", [])]


def _clean_response(raw: str) -> str:
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    return _repair_backslashes(raw)


def parse_json_response(raw: str) -> list[dict]:
    """Extract and parse flashcards JSON array from raw model text."""
    raw = _clean_response(raw)
    try:
        data = json.loads(raw, strict=False)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}|\[.*\]", raw, re.DOTALL)
        if not m:
            raise
        data = json.loads(m.group(0), strict=False)
    if isinstance(data, dict):
        data = data.get("flashcards", [])
    if not isinstance(data, list):
        raise json.JSONDecodeError("no flashcard list in response", raw, 0)
    return _valid_cards(data)


def _split_chunk(chunk: Chunk) -> list[Chunk]:
    """Halve a chunk whose cards did not fit in one reply. Returns [] if it is too small."""
    if len(chunk.text) >= 1500:
        pieces = split_long_text(chunk.text, len(chunk.text) // 2 + 200)
        return [
            replace(chunk, text=piece, images=chunk.images if n == 0 else [])
            for n, piece in enumerate(pieces)
        ]
    if len(chunk.images) > 1:
        half = len(chunk.images) // 2
        return [
            replace(chunk, images=chunk.images[:half]),
            replace(chunk, images=chunk.images[half:], text=""),
        ]
    return []


def _short(error: object, limit: int = 300) -> str:
    """Provider errors are often pages of JSON: keep one readable line."""
    text = " ".join(str(error).split())
    return text if len(text) <= limit else text[:limit] + "..."


def _is_image_rejection(error: Exception) -> bool:
    return bool(re.search(
        r"image|vision|multi-?modal|content (?:must|should) be (?:a )?string", str(error), re.I
    ))


class FlashcardGenerator:
    """
    Core engine to generate flashcard decks from files, raw notes, or byte streams.
    """

    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        chunk_chars: int = DEFAULT_CHUNK_CHARS,
        max_tokens: int = 16000,
        workers: int = 4,
        retries: int = 2,
        instructions: str | None = None,
        system_prompt: str | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        oxr: str | None = None,
        ocr_mode: str | None = None,
        ocr_engine: str | None = None,
        handwritten: bool = False,
        vision_model: str | None = None,
        review: bool = False,
        save_latest: bool = True,
        clock: Callable[[], datetime] | None = None,
    ):
        """
        ocr_engine: "off", "local" (RapidOCR on this CPU), "vision", "mistral" or "oxr".
        The default is FLASHCARD_OCR, else OXR if configured, else local OCR if installed.
        oxr: "free" for SoMark's hosted API (uploads pages), or your own server URL.
        ocr_mode: "auto" reads only pages that need it; "always" reads every page.
        handwritten: read every page with a vision model (or the chosen cloud engine).
        review: a second model pass that checks cards against the notes (about 2x the cost).
        save_latest: after each successful run, replace flashcards.json (or FLASHCARD_OUTPUT).
        clock: returns the time recorded as a deck's generated_at. Default: the current UTC time.
        """
        load_env()
        self.model = model or default_model()
        api_key = api_key or default_api_key(self.model)
        self.ocr = create_engine(
            ocr_engine, oxr=oxr, mode=ocr_mode, handwritten=handwritten,
            vision_model=vision_model, model=self.model, api_key=api_key,
        )
        self.review = review
        self.save_latest = save_latest
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.api_key = api_key
        self.chunk_chars = chunk_chars
        self.max_tokens = max_tokens
        self.workers = max(1, workers)
        self.retries = retries
        self.instructions = instructions
        self.system_prompt = system_prompt
        self.on_progress = on_progress
        self._no_vision_models: set[str] = set()
        self._warnings: list[str] = []
        self._progress: tuple[int, int] = (0, 0)

    def _warn(self, message: str) -> None:
        log(f"  ! {message}")
        self._warnings.append(message)

    def _complete(self, chunk: Chunk, with_images: bool):
        return self._request(build_messages(
            chunk=chunk,
            extra_instructions=self.instructions,
            system_prompt=self.system_prompt,
            with_images=with_images,
        ))

    def _notify(self, message: str) -> None:
        log(f"  {message}")
        if self.on_progress:
            self.on_progress(*self._progress, message)

    def _request(self, messages: list[dict]):
        import litellm

        litellm.suppress_debug_info = True
        extra_kwargs: dict = {}
        if self.api_key:
            extra_kwargs["api_key"] = self.api_key
        if os.environ.get("LLM_API_BASE") and self.model == os.environ.get("LLM_MODEL"):
            extra_kwargs["api_base"] = os.environ["LLM_API_BASE"]
        return call_with_rate_limit(lambda: litellm.completion(
            model=self.model,
            messages=messages,
            max_tokens=self.max_tokens,
            num_retries=0,  # retries are handled here, with the delay the provider asks for
            drop_params=True,
            **extra_kwargs,
        ), self.model, self._notify)

    def _call_llm(self, chunk: Chunk, depth: int = 0) -> list[dict]:
        import litellm

        where = f"{chunk.source} ({chunk.location})"
        fatal = (
            litellm.AuthenticationError, litellm.NotFoundError, litellm.PermissionDeniedError,
            litellm.RateLimitError, litellm.ServiceUnavailableError,  # already waited out by _request
        )
        last_err: Exception | None = None
        salvaged: list[dict] = []
        attempt = 0

        if chunk.images and self.model not in self._no_vision_models:
            if model_sees_images(self.model, self.api_key) is False:
                self._no_vision_models.add(self.model)

        while attempt <= self.retries:
            with_images = bool(chunk.images) and self.model not in self._no_vision_models
            if chunk.images and not with_images:
                self._warn(
                    f"{where}: {self.model} cannot read images, so {len(chunk.images)} page image(s) "
                    + ("were ignored (recognized text was still used; diagrams may be missed)."
                       if chunk.text else "were ignored. Use a vision model or turn on OCR.")
                )
                if not chunk.text:
                    return []
            try:
                resp = self._complete(chunk, with_images)
            except litellm.ContextWindowExceededError:
                halves = _split_chunk(chunk) if depth < 3 else []
                if not halves:
                    raise
                return [c for h in halves for c in self._call_llm(h, depth + 1)]
            except litellm.BadRequestError as e:
                if with_images and _is_image_rejection(e):
                    self._no_vision_models.add(self.model)
                    continue  # retry text-only without using up an attempt
                raise
            except fatal:
                raise
            except Exception as e:
                last_err = e
                if attempt == self.retries:
                    raise
                time.sleep(2 ** (attempt + 1))
                attempt += 1
                continue

            choice = resp.choices[0]
            content = choice.message.content or ""
            if choice.finish_reason == "length":
                halves = _split_chunk(chunk) if depth < 3 else []
                if halves:
                    log(f"  ! {where}: reply was cut off; splitting into smaller requests")
                    return [c for h in halves for c in self._call_llm(h, depth + 1)]
                cards = _valid_cards(_salvage_cards(_clean_response(content)))
                self._warn(f"{where}: reply hit max_tokens; kept {len(cards)} complete card(s)")
                return self._attribute(cards, chunk)
            try:
                return self._attribute(parse_json_response(content), chunk)
            except json.JSONDecodeError as e:
                last_err = e
                salvaged = _valid_cards(_salvage_cards(_clean_response(content))) or salvaged
                log(f"  ! {where}: bad JSON from model (attempt {attempt + 1}/{self.retries + 1})")
                attempt += 1

        if salvaged:
            self._warn(f"{where}: model returned malformed JSON; recovered {len(salvaged)} card(s)")
            return self._attribute(salvaged, chunk)
        raise RuntimeError(f"Could not get valid JSON after {self.retries + 1} attempts: {last_err}")

    @staticmethod
    def _attribute(cards: list[dict], chunk: Chunk) -> list[dict]:
        """Attach the source, keeping the model's page citation only if it is real."""
        for c in cards:
            cited = str(c.get("location", "")).strip().strip("[]").lower()
            c["source"] = chunk.source
            c["location"] = cited if cited in chunk.labels else chunk.location
            c.pop("id", None)
        return cards

    def _review(self, chunk: Chunk, cards: list[dict]) -> list[dict]:
        """Second pass over one chunk. Any problem keeps the original cards."""
        draft = [{k: v for k, v in c.items() if k != "source"} for c in cards]
        with_images = bool(chunk.images) and self.model not in self._no_vision_models
        messages = build_messages(
            chunk=chunk, extra_instructions=self.instructions,
            system_prompt=REVIEW_PROMPT, with_images=with_images,
        )
        draft_text = "\n\n--- DRAFT CARDS ---\n" + json.dumps({"flashcards": draft}, ensure_ascii=False)
        if with_images:
            messages[1]["content"].append({"type": "text", "text": draft_text})
        else:
            messages[1]["content"] += draft_text
        try:
            resp = self._request(messages)
            if resp.choices[0].finish_reason == "length":
                raise ValueError("review reply was cut off")
            reviewed = parse_json_response(resp.choices[0].message.content or "")
            if len(reviewed) < len(cards) / 2:
                raise ValueError("review removed more than half the cards")
        except Exception as e:
            self._warn(f"{chunk.source} ({chunk.location}): review skipped, cards are unreviewed ({_short(e)})")
            return cards
        return self._attribute(reviewed, chunk)

    def _process_chunk(self, chunk: Chunk) -> list[dict]:
        cards = self._call_llm(chunk)
        return self._review(chunk, cards) if self.review and cards else cards

    def _finalize_cards(self, raw_cards: list[dict], docs: list[Document]) -> FlashcardDeck:
        seen = set()
        cards: list[Flashcard] = []
        dropped: list[str] = []
        for c in raw_cards:
            problem = card_problem(c)
            if problem:
                dropped.append(problem)
                continue
            q = str(c.get("question", "")).strip()
            key = _norm(q)
            if not key or key in seen:
                continue
            seen.add(key)
            cards.append(Flashcard.from_dict(c))

        sources_summary = [
            {"file": d.name, "cards": sum(1 for c in cards if c.source == d.name)}
            for d in docs
        ]

        if dropped:
            self._warn(f"Removed {len(dropped)} unusable card(s): {', '.join(sorted(set(dropped)))}")

        return FlashcardDeck(
            cards=cards,
            model=self.model,
            generated_at=self.clock().isoformat(timespec="seconds"),
            sources=sources_summary,
            warnings=list(dict.fromkeys(
                [w for d in docs for w in d.warnings] + self._warnings
            )),
        )

    def generate_from_documents(self, docs: list[Document]) -> FlashcardDeck:
        """Process pre-extracted Document objects and return a FlashcardDeck."""
        self._warnings = []
        valid_docs = [d for d in docs if d.segments]
        if not valid_docs:
            raise ValueError("No extractable content found in provided documents")

        chunks = chunk_documents(valid_docs, max_chars=self.chunk_chars)
        total_chunks = len(chunks)
        self._progress = (0, total_chunks)
        log(f"Generating flashcards with {self.model} — {total_chunks} chunk(s) across {len(valid_docs)} document(s)...")

        results: dict[int, list[dict]] = {}
        failures: list[str] = []
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            futures = {
                pool.submit(self._process_chunk, ch): idx
                for idx, ch in enumerate(chunks)
            }
            completed_count = 0
            for fut in as_completed(futures):
                idx = futures[fut]
                ch = chunks[idx]
                completed_count += 1
                self._progress = (completed_count, total_chunks)
                try:
                    cards = fut.result()
                    results[idx] = cards
                    status_msg = f"Completed [{completed_count}/{total_chunks}] {ch.source} ({ch.location}): {len(cards)} cards"
                    log(f"  {status_msg}")
                    if self.on_progress:
                        self.on_progress(completed_count, total_chunks, status_msg)
                except Exception as e:
                    results[idx] = []
                    status_msg = f"Failed [{completed_count}/{total_chunks}] {ch.source} ({ch.location}): {_short(e)}"
                    log(f"  {status_msg}")
                    failures.append(status_msg)
                    self._warnings.append(f"No cards for {ch.source} ({ch.location}): {_short(e)}")
                    if self.on_progress:
                        self.on_progress(completed_count, total_chunks, status_msg)

        all_raw_cards = [card for i in range(total_chunks) for card in results.get(i, [])]
        # Never report success (or overwrite an output file) when nothing worked.
        problems = failures or self._warnings  # e.g. every scan skipped by a text-only model
        if problems and not all_raw_cards:
            raise GenerationError(f"No flashcards could be generated. First problem: {problems[0]}")
        deck = self._finalize_cards(all_raw_cards, valid_docs)
        if self.save_latest:
            deck.save_latest()
        return deck

    def generate_from_file(self, path: str | Path) -> FlashcardDeck:
        """Extract and generate flashcards from a single file path."""
        doc = extract_from_file(path, ocr=self.ocr)
        return self.generate_from_documents([doc])

    def generate_from_files(self, paths: Sequence[str | Path]) -> FlashcardDeck:
        """Extract and generate flashcards from multiple file paths."""
        docs = [extract_from_file(p, ocr=self.ocr) for p in paths]
        return self.generate_from_documents(docs)

    def generate_from_bytes(self, data: bytes, filename: str) -> FlashcardDeck:
        """Extract and generate flashcards from in-memory binary data."""
        doc = extract_from_bytes(data, filename, ocr=self.ocr)
        return self.generate_from_documents([doc])

    def generate_from_text(self, text: str, name: str = "notes.txt") -> FlashcardDeck:
        """Generate flashcards from raw notes text."""
        doc = extract_from_text(text, name=name)
        return self.generate_from_documents([doc])

    def generate(self, target: str | Path | bytes | Sequence[str | Path | bytes], **kwargs) -> FlashcardDeck:
        """
        Universal entrypoint: accepts file path, file paths list, raw notes text, or bytes.
        """
        if isinstance(target, (bytes, bytearray)):
            filename = kwargs.get("filename", "notes.bin")
            return self.generate_from_bytes(target, filename)

        if isinstance(target, (list, tuple)):
            # List of file paths
            return self.generate_from_files(target)

        # Single string or Path
        text = str(target)
        single_line = "\n" not in text.strip() and len(text) < 1024
        if isinstance(target, Path) or single_line:
            p = Path(text).expanduser()
            try:
                exists = p.is_file()
            except OSError:  # e.g. a sentence too long to be a filename (Python < 3.12)
                exists = False
            if exists:
                return self.generate_from_file(p)
            # A mistyped filename must not silently become "notes" for the model.
            if isinstance(target, Path) or p.suffix.lower() in SUPPORTED_EXTS:
                raise FileNotFoundError(f"File not found: {p}")

        # Multi-line string or non-existent file path: treat as raw text
        return self.generate_from_text(str(target), name=kwargs.get("name", "notes.txt"))
