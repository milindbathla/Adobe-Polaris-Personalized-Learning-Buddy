# ⚡ Flashcards AI

For Polaris use the library or CLI. The optional standalone web interface is absent from this checkout. Installing Streamlit alone cannot restore `flashcards.web.app`. Five test modules import that interface during collection. Keep generated decks outside the source tree by setting `FLASHCARD_OUTPUT`. The integrated migration is `backend/migrations/0020_flashcards.sql`. The package copy is for standalone installs and tests. Apply only one migration path to a given database.

> A Python library and command-line tool that turns notes, slides, documents and images into spaced-repetition flashcards using an LLM.

```python
from flashcards import FlashcardGenerator

generator = FlashcardGenerator(model="openrouter/openai/gpt-5.4", save_latest=False)
deck = generator.generate_from_file("lecture.pdf")

for card in deck:
    print(card.question, "->", card.answer_text)
```

**Contents:** [Add it to your project](#-add-it-to-your-project) · [Use it in your code](#-use-it-in-your-code) · [Use it in a web app](#-use-it-in-a-web-app) · [API reference](#-api-reference) · [Settings](#%EF%B8%8F-settings) · [Reading your notes](#-reading-your-notes) · [Command line](#%EF%B8%8F-command-line-interface-cli) · [Database](#%EF%B8%8F-database-schema-student-schema--2-table-design--engine-local-file-storage) · [Troubleshooting](#-troubleshooting)

## 🌟 What it does

- **Reads** PDF, Word (`.docx`), PowerPoint (`.pptx`, with speaker notes), plain text and markup (`.txt`, `.md`, `.csv`, `.json`, `.tex` and others), HTML, and images (`.png`, `.jpg`, `.webp`, `.tiff` and others). Input can be a file path, bytes or a string.
- **Writes cards** with a type (`basic`, `definition`, `cloze`, `list`), difficulty, topic, tags, and the file and page or slide each one came from. Repeated questions are removed.
- **Works with many model providers** through [LiteLLM](https://docs.litellm.ai/docs/providers): OpenRouter (what this project uses), Anthropic, OpenAI, Groq, DeepSeek, Ollama and others.
- **Exports** to JSON, CSV, Anki TSV, Markdown and a single-file HTML study viewer.
- **Saves to Postgres** (optional).

> ⚠️ **Cards can be wrong.** The model can misread notes, especially handwriting and equations, or add details that are not in them. Let users check and edit cards before relying on them, and show them `deck.warnings`.

---

## 📦 Add It to Your Project

You need Python 3.9 or newer, and an API key for your model provider (or a local model).

### 1. Install

Get this folder (the one holding `pyproject.toml`), then install it **from its path** into your project's virtual environment. Do not run `pip install flashcards`: that installs by name from the package index, not from this folder.

```bash
pip install /path/to/flashcards          # normal install
pip install -e /path/to/flashcards       # editable: your changes to this folder apply immediately
```

Optional features:

| Extra | Adds | Install |
|-|-|-|
| `local-ocr` | Reading printed scans on your own CPU | `pip install "/path/to/flashcards[local-ocr]"` |
| `layout` | Better headings and reading order in typed PDFs | `pip install "/path/to/flashcards[layout]"` |
| `db` | Saving decks to Postgres | `pip install "/path/to/flashcards[db]"` |
| `streamlit` | The Streamlit test UI | `pip install "/path/to/flashcards[streamlit]"` |
| `all` | Everything above | `pip install "/path/to/flashcards[all]"` |

To list it as a dependency in your project's `requirements.txt`, add a line with the path, for example `./vendor/flashcards`.

### 2. Set your model and key

Inside this repository the settings come from its one root `.env` (D53, documented in the root `.env.example`):
with nothing set, flashcards uses the shared `LLM_MODEL` and `LLM_API_KEY`. To use another model, set it there
or as environment variables:

```bash
FLASHCARD_MODEL=openrouter/openai/gpt-5.4   # any LiteLLM model name
OPENROUTER_API_KEY=your-key                 # that provider's key; or ANTHROPIC_API_KEY, OPENAI_API_KEY, ...
```

If you set no model, the default is `openrouter/openai/gpt-5.4`. For a local model, use a name such as `ollama/llama3.1:8b`.

### 3. Check the setup

```bash
flashcards extract lecture.pdf     # shows the text read from your file; does not call the card model
flashcards generate lecture.pdf    # makes cards and writes flashcards.json
```

`extract` can still send pages to a remote OCR service if you have configured one.

---

## 🚀 Use It in Your Code

### Before you start

| Behaviour | What to do |
|-|-|
| By default, each successful run **replaces `flashcards.json`** in the current folder. | Pass `save_latest=False` in an app or service. |
| `generate()` and `create_flashcards()` treat a string as a **file path** if that file exists. | For text typed by a user, always call `generate_from_text()`. Otherwise a user could make your app read a file on your server. |
| If only some parts fail, **no exception is raised**. You get a deck with fewer cards. | Always check `deck.warnings`. |
| Creating a generator **loads `.env`**: the repository's root `.env` inside this repository, else the nearest one from the current folder. Variables already set are not overwritten. | Check which `.env` your app will pick up. |
| Calls **block**, and can take many minutes on long or handwritten notes or busy free tiers. | Run them in a background job. |
| One generator keeps the progress and warnings of its current run. | Create **one generator per request or thread**. Do not share one. |
| Note content is **sent to your model provider**, and to a remote OCR service if you choose one. | Tell your users. See [Reading your notes](#-reading-your-notes). |
| Progress messages are printed to **stderr**. | Redirect stderr if you need quiet output. |

### One line

```python
import flashcards

deck = flashcards.create_flashcards("lecture_notes.pdf", save_latest=False)
deck.to_anki_tsv("deck_for_anki.tsv")
```

### Choose the input method

```python
from flashcards import FlashcardGenerator

generator = FlashcardGenerator(save_latest=False)

deck = generator.generate_from_file("lecture.pdf")
deck = generator.generate_from_files(["lecture.pdf", "slides.pptx", "summary.docx"])
deck = generator.generate_from_text("GDP is the total market value of ...", name="economics.txt")

# Bytes, for uploads. The filename's extension decides how the data is read.
with open("lecture.pdf", "rb") as f:
    deck = generator.generate_from_bytes(f.read(), filename="lecture.pdf")
```

### Configure it

```python
generator = FlashcardGenerator(
    model="anthropic/claude-sonnet-5-5",
    api_key="your-api-key",              # optional if set in the environment
    instructions="Focus on formulas and definitions",
    ocr_engine="local",                  # "off", "local", "vision", "mistral" or "oxr"
    review=True,                         # second pass that checks cards (about 2x cost)
    save_latest=False,
)
```

`ocr_engine="local"` needs the `local-ocr` extra. For handwriting, use `handwritten=True` with a model that can read images.

### Handle errors

```python
from flashcards import FlashcardGenerator
from flashcards.generator import GenerationError

try:
    generator = FlashcardGenerator(save_latest=False)
    deck = generator.generate_from_file(path)
except FileNotFoundError:
    ...   # the path is wrong
except ValueError as e:
    ...   # bad setting, unsupported file type, or nothing readable in the file
except GenerationError as e:
    ...   # no cards could be made, e.g. a wrong API key or model name
else:
    if not deck.cards:
        ...   # the run finished but produced no usable cards
    for warning in deck.warnings:
        print("Warning:", warning)   # skipped or degraded content
```

A damaged file can raise other exceptions from the library that reads it. For user uploads, also catch `Exception` at your app's outer edge and log it.

### Show progress

```python
def on_progress(done: int, total: int, message: str) -> None:
    print(f"{done}/{total} {message}")

generator = FlashcardGenerator(on_progress=on_progress, save_latest=False)
```

The callback can be called from a worker thread, so keep it thread-safe. It reports card generation. It does not report the page-by-page reading of files that happens first.

### Work with the cards

```python
print(len(deck), deck.topics, deck.difficulties)

easy = deck.filter(difficulty="easy")
matches = deck.filter(search="gradient descent")

for card in deck:
    print(card.question)
    print(card.answer_text)             # card.answer can be a string or a list
    print(card.source, card.location)   # e.g. "lecture.pdf", "page 3"
```

### Export and reload

```python
from flashcards import FlashcardDeck, export_deck_to_html

deck.to_json("deck.json")
deck.to_csv("deck.csv")
deck.to_anki_tsv("deck.tsv")
deck.to_markdown("deck.md")
export_deck_to_html(deck, "study.html")   # math needs an internet connection to render

deck = FlashcardDeck.from_json("deck.json")
data = deck.to_dict()                     # a plain dict, ready for a JSON response
```

Each `to_...` method also returns the content as a string, so the file path is optional.

---

## 🌐 Use It in a Web App

The module does not need its own server: call it from yours. This FastAPI example accepts an upload. It uses `fastapi`, `uvicorn` and `python-multipart`, which are installed with the package.

```python
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile

from flashcards import FlashcardGenerator
from flashcards.generator import GenerationError

app = FastAPI()
MAX_BYTES = 20 * 1024 * 1024
ALLOWED = {".pdf", ".docx", ".pptx", ".txt", ".md", ".png", ".jpg", ".jpeg"}


# A plain "def": FastAPI runs it in a worker thread, so the blocking call does not freeze the server.
@app.post("/flashcards")
def make_flashcards(file: UploadFile):
    name = Path(file.filename or "notes.txt").name
    if Path(name).suffix.lower() not in ALLOWED:
        raise HTTPException(415, "Unsupported file type")
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "File is too large")
    try:
        generator = FlashcardGenerator(save_latest=False)   # one per request
        deck = generator.generate_from_bytes(data, name)
    except GenerationError as e:
        print(f"Generation failed: {e}")                    # may contain provider details
        raise HTTPException(502, "Could not generate flashcards")
    except ValueError as e:
        raise HTTPException(422, str(e))
    return deck.to_dict()
```

Save it as `main.py`, run `uvicorn main:app`, and send a file:

```bash
curl -F "file=@lecture.pdf" http://127.0.0.1:8000/flashcards
```

Before real users reach it, add **authentication, rate limits and a limit on pages or cost**: every request spends your model credits, and the library itself limits none of these. For long documents, return a job ID and generate in a background worker, so the HTTP request does not time out.

---

## 📖 API Reference

### `FlashcardGenerator(...)`

All arguments are optional.

| Argument | Default | Meaning |
|-|-|-|
| `model` | `FLASHCARD_MODEL`, else `anthropic/claude-opus-5-5` | LiteLLM model name |
| `api_key` | from the environment | Key for that provider |
| `instructions` | `None` | Extra guidance, e.g. `"Make cards in Spanish"` |
| `system_prompt` | `None` | Replaces the built-in card-writing prompt |
| `chunk_chars` | `3000` | Most text sent in one request |
| `max_tokens` | `16000` | Reply limit for each card request |
| `workers` | `4` | Parallel card requests |
| `retries` | `2` | Retries for failed requests and invalid JSON |
| `ocr_engine` | `FLASHCARD_OCR`, else OXR if configured, else `local` if installed, else off | How scans and pictures are read |
| `ocr_mode` | `"auto"` | `"always"` sends every page to OCR |
| `handwritten` | `False` | Reads every page with a vision model, or with `mistral` / `oxr` if selected |
| `vision_model` | `FLASHCARD_VISION_MODEL`, else `model` | Model used for vision transcription |
| `oxr` | `FLASHCARD_OXR` | `"free"` or your OXR server URL |
| `review` | `False` | Second pass that checks the cards |
| `on_progress` | `None` | Called as `(done, total, message)` |
| `save_latest` | `True` | Replace `flashcards.json` after a successful run |
| `clock` | current UTC time | Function that returns the time stored as `generated_at` |

| Method | Input |
|-|-|
| `generate_from_file(path)` | One file |
| `generate_from_files(paths)` | Several files, one combined deck |
| `generate_from_bytes(data, filename)` | File contents in memory |
| `generate_from_text(text, name="notes.txt")` | Text |
| `generate_from_documents(docs)` | `Document` objects from the extraction functions |
| `generate(target)` | Guesses the input type. Use only with trusted input. |

All return a `FlashcardDeck`. `create_flashcards(notes, model=None, api_key=None, instructions=None, **kwargs)` creates a generator and calls `generate`.

### `FlashcardDeck`

| Member | Meaning |
|-|-|
| `cards` | List of `Flashcard`. The deck also supports `len()`, loops and indexing. |
| `warnings` | Anything skipped or degraded |
| `model`, `generated_at`, `sources` | How and when it was made, and the card count for each file |
| `topics`, `difficulties`, `types`, `source_names` | Values found in the deck |
| `filter(topic, difficulty, card_type, source, search)` | A new, filtered deck |
| `add(card)`, `extend(cards)` | Add cards |
| `to_dict()`, `to_json()`, `to_csv()`, `to_anki_tsv()`, `to_markdown()` | Export |
| `FlashcardDeck.from_dict(data)`, `FlashcardDeck.from_json(path_or_string)` | Load |

### Deck JSON

This is what `to_dict()` and `to_json()` produce. Use it as the contract with a frontend or another service.

```json
{
  "generated_at": "2026-01-15T10:30:00+00:00",
  "model": "openrouter/openai/gpt-5.4",
  "sources": [{"file": "lecture.pdf", "cards": 1}],
  "total_cards": 1,
  "warnings": [],
  "flashcards": [
    {
      "id": "3f9a1c0b7d2e",
      "question": "What is gross domestic product?",
      "answer": "The total market value of all final goods and services produced in an economy in a period.",
      "type": "definition",
      "topic": "National income",
      "difficulty": "easy",
      "tags": ["gdp"],
      "source": "lecture.pdf",
      "location": "page 1"
    }
  ]
}
```

- `answer` is a string **or** a list of strings. Handle both.
- Questions and answers can contain LaTeX math (`$...$`), so your frontend needs a math renderer to show it.
- Treat card text as untrusted: escape it before putting it in HTML.
- An `id` is built from the file name and the question. It stays the same only if both do, and the model may word a question differently on the next run.

### Reading files without making cards

```python
from flashcards import extract_from_file

document = extract_from_file("lecture.pdf")
for segment in document.segments:
    print(segment.label, segment.text[:200])
print(document.warnings)
```

`extract_from_bytes(data, filename)` and `extract_from_text(text)` work the same way. Without an `ocr` engine argument, these do no OCR.

---

## ⚙️ Settings

All are optional environment variables.

| Variable | Purpose |
|-|-|
| `FLASHCARD_MODEL` | Model that writes cards |
| `FLASHCARD_VISION_MODEL` | Model for vision transcription |
| `FLASHCARD_OCR` | `local`, `vision`, `mistral`, `oxr` or `off` |
| `FLASHCARD_OCR_MODE` | `auto` or `always` |
| `FLASHCARD_OXR`, `OXR_API_KEY` | OXR server and key |
| `MISTRAL_API_KEY`, `FLASHCARD_MISTRAL_OCR_MODEL` | Mistral OCR |
| `FLASHCARD_LAYOUT` | `off` for faster, plain PDF text extraction |
| `FLASHCARD_CACHE` | `off` to stop keeping recognized text on disk |
| `FLASHCARD_OUTPUT` | Where the latest deck is written |
| `FLASHCARD_DATABASE_URL` or `DATABASE_URL` | Postgres connection |
| `FLASHCARD_UPLOAD_DIR` | Where uploaded files are kept when saving decks |

Provider keys use LiteLLM's names, such as `OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY` and `OPENAI_API_KEY`.

---

## 🔍 Reading Your Notes

Each PDF page is routed to the cheapest method that can read it. Typed pages are read straight from the PDF (with headings and reading order when PyMuPDF4LLM is installed). Scans, photos and pictures go to an OCR engine.

| `--ocr` | Best for | Cost and privacy |
|-|-|-|
| `local` (default if installed) | Printed or typed scans | Free; recognition runs on your CPU. Weak on handwriting and equations. |
| `vision` | Handwriting, equations, diagrams | Your vision LLM transcribes each page. Costs API credits; page images go to that provider. |
| `mistral` | Scans, tables, equations | Needs `MISTRAL_API_KEY`. Paid service. |
| `oxr` | Scans, tables, equations | See below. |
| `off` | | Scanned pages go to the card model as images. |

```bash
pip install rapidocr onnxruntime pymupdf4llm        # local OCR and layout-aware text

flashcards generate scan.pdf                                      # local OCR where needed
flashcards generate ipad_notes.pdf --handwritten                  # every page read by a vision model
flashcards generate notes.pdf --ocr vision --vision-model <provider/model>
flashcards generate notes.pdf --review                            # double-check cards (about 2x cost)
flashcards extract notes.pdf --ocr local                          # inspect what was read; no LLM needed
```

- **Use `--handwritten` for handwriting and for slides where equations are pictures.** Automatic checks cannot always detect these. It reads every page with a vision model, or with `--ocr mistral` / `--ocr oxr` if you choose one. The transcription also describes diagrams, so a text-only card model can use them.
- With `local`, the picture of each scanned page is also sent to the card model, so a vision-capable model can correct OCR mistakes. A text-only model uses the OCR text alone. Pages that are hard to read produce a warning.
- `auto` mode (default) reads only pages that need it; `--ocr-mode always` sends every page to `vision`, `mistral` or `oxr`. `local` never replaces a good text layer.
- If an engine fails on a page, that page falls back to local extraction and you get a warning.
- Results are cached in `~/.cache/flashcards/ocr`, which contains your notes' text. Disable with `FLASHCARD_CACHE=off`.
- Layout-aware extraction is much slower than plain extraction on long documents. Set `FLASHCARD_LAYOUT=off` for speed.
- All settings can go in the repository's root `.env`; see the root `.env.example`.

**Rate limits:** when a provider says to slow down, the app waits as long as it asks and then continues (busy-server errors are retried over about two minutes), so long documents take longer on free tiers instead of losing pages. Daily limits and empty balances fail straight away.

**Image support:** if a model is not known to read images, the app first asks it to read a random number from a test image. Some providers silently drop images instead of returning an error.

**Card quality:** cards that only make sense with the notes open ("what does the figure above show?") are removed. `--review` adds a second pass that checks the cards against the notes, fixes or removes bad ones, and fills gaps. If that pass fails, the original cards are kept.

### OXR

*Powered by [SoMark OXR](https://github.com/SoMarkAI/OXR).*

- `--oxr free` (or `free-cn`) uses SoMark's hosted API. No key is needed, requests are queued, and **the OXR FAQ says data sent here is used to improve their model**. Don't send confidential material.
- `--oxr http://host:8000/v1` uses your own server. OXR officially needs Linux and an NVIDIA GPU with 24 GB or more. Set `OXR_API_KEY` if your server needs a key.
- OXR is mainly trained on Chinese and English, and its FAQ says photos of documents are not a focus.
- OXR has [its own license](https://github.com/SoMarkAI/OXR/blob/main/LICENSE) with attribution and commercial-use conditions.

---

## 🛠️ Command-Line Interface (CLI)

Installing the package adds the `flashcards` command. `python -m flashcards` does the same.

```bash
flashcards generate notes.pdf                                   # writes flashcards.json
flashcards generate lecture.pdf slides.pptx -o deck.json        # also writes deck.json
flashcards generate lecture.pdf -m openrouter/openai/gpt-5-mini --instructions "Focus on definitions"
flashcards generate lecture.pdf --format anki -o deck.tsv       # also: csv, md, html, json
flashcards generate chapter1.pdf chapter2.pdf --split           # one JSON deck per input file
flashcards extract lecture.pdf                                  # inspect extracted text
flashcards generate --help                                      # all options
```

From this folder, `python run.py notes.pdf -o deck.json` also works.

---

## 🖥️ Web UI (Local Testing Only)

The UI in `flashcards/web/` is a testing tool and is **not part of the repository**: `.gitignore` excludes it. You do not need it to use the library. If your copy has the folder:

```bash
flashcards ui                          # http://127.0.0.1:8000
flashcards ui --framework streamlit    # needs the streamlit extra
```

It has no login, so do not expose it to other people. Without the folder, `flashcards ui` does not work.

---

## 💾 Latest Deck

Unless you pass `save_latest=False`, every successful run (library or command line, and the test UI) replaces `flashcards.json` in the folder you run it from. A failed run leaves the file as it was. To keep a deck, copy it or pass `-o another_name.json`. Set `FLASHCARD_OUTPUT` to keep the latest deck somewhere else.

---

## 🗄️ Database Schema (`student` Schema — 2-Table Design + Engine-Local File Storage)

The Flashcard Engine lives in its own dedicated top-level folder (`flashcards/`), and all student-uploaded files are stored and organized directly inside that folder:
1. **The uploaded file itself is saved locally inside the `flashcards/` engine folder**, organized by student and deck:
   `flashcards/uploads/<student_id>/<deck_id>/<file_name>`
2. **All deck metadata, relative file paths/hashes, warnings, and generated flashcards are stored in Postgres under the `student` schema** in **2 clean tables**:
   - **`student.flashcard_deck`** (+ `student.flashcard_deck_history`)
   - **`student.flashcard`** (+ `student.flashcard_history`)

Lists of source files (`sources`), warnings (`warnings`), and card tags (`tags`) live directly as **`JSONB` columns** on those two tables (matching the rest of our database conventions in `0001_kb_and_student.sql`), eliminating 3 extra join tables while remaining easy to inspect and edit in Adminer.

```text
Flashcard Engine Folder: flashcards/uploads/<student_id>/<deck_id>/<file_name>
                                     ▲
                                     │ (local_path + file_sha256 in sources JSONB)
student.student (student_id)         │
   └── 1──* student.flashcard_deck (+ _history)
               └── 1──* student.flashcard (+ _history)
```

### 1. `student.flashcard_deck`: one row per student generation run

| Column | Type | Constraints | Purpose / From the deck JSON |
|-|-|-|-|
| `deck_id` | TEXT | Primary key | UUID / deterministic deck ID (`id`) |
| `student_id` | TEXT | Not null, FK to `student.student(student_id)` | Owner student ID |
| `title` | TEXT | Not null, default `''` | Deck title |
| `course_code` | TEXT | Not null, default `''` | Optional natural key to `kb.catalogue_course` / `kb.course` |
| `topic_id` | TEXT | Not null, default `''` | Optional natural key to `kb.topic` / `kb.workbook_topic` |
| `skill_id` | TEXT | Not null, default `''` | Optional natural key to `kb.skill` / `kb.noncourse_skill` / `kb.course_skill` |
| `model` | TEXT | Not null | LiteLLM model identifier (`model`) |
| `sources` | JSONB | Not null, default `'[]'::jsonb` | Array of uploaded file metadata:<br>`[{"file_name": "notes.pdf", "local_path": "flashcards/uploads/S1024/<deck_id>/notes.pdf", "file_sha256": "...", "byte_size": 104857}]` |
| `warnings` | JSONB | Not null, default `'[]'::jsonb` | Array of extraction/generation warnings (`["page 4 blurry"]`) |
| `generated_at` | TIMESTAMPTZ | Not null | Generation timestamp (`generated_at`, from injected clock) |
| `origin`, `extra`, `version`, `valid_from`, `invalid_at` | — | Bi-temporal & provenance columns | Tracked by `admin.enable_history('student', 'flashcard_deck')` |

### 2. `student.flashcard`: one row per flashcard

| Column | Type | Constraints | Purpose / From the deck JSON |
|-|-|-|-|
| `deck_id` | TEXT | Primary key, FK to `student.flashcard_deck(deck_id)` | Parent deck |
| `card_id` | TEXT | Primary key | `flashcards[].id` (unique within a deck) |
| `student_id` | TEXT | Not null, FK to `student.student(student_id)` | Owner student ID (indexed for fast per-student queries) |
| `position` | INTEGER | Not null, `UNIQUE (deck_id, position)` | Order in the deck |
| `question` | TEXT | Not null | Front of card (`question`) |
| `answer` | TEXT | Not null | Back of card (`answer`; a list is stored as a JSON array string) |
| `answer_is_list` | BOOLEAN | Not null, default `FALSE` | `TRUE` when `answer` is a JSON array |
| `type` | TEXT | `'basic'`, `'definition'`, `'cloze'`, or `'list'` | Card format (`type`) |
| `difficulty` | TEXT | `'easy'`, `'medium'`, or `'hard'` | Card difficulty (`difficulty`) |
| `topic` | TEXT | Not null, default `''` | Topic label extracted from the notes (`topic`) |
| `topic_id` | TEXT | Not null, default `''` | Optional resolved KB `topic_id` |
| `skill_id` | TEXT | Not null, default `''` | Optional resolved KB `skill_id` (`sk_*` / `nc_*` / `cs_*`) |
| `tags` | JSONB | Not null, default `'[]'::jsonb` | Deduplicated string tags (`["thermodynamics", "first-law"]`) |
| `source_file` | TEXT | Not null, default `''` | Which uploaded file in `flashcard_deck.sources` this card came from (`source`) |
| `location` | TEXT | Not null, default `''` | Citation inside the file (`"page 3"`, `"slide 2"`) |
| `origin`, `extra`, `version`, `valid_from`, `invalid_at` | — | Bi-temporal & provenance columns | Tracked by `admin.enable_history('student', 'flashcard')` |

### SQL (PostgreSQL — `student` Schema)

```sql
CREATE TABLE student.flashcard_deck (
    deck_id       TEXT        PRIMARY KEY,
    student_id    TEXT        NOT NULL REFERENCES student.student(student_id) ON UPDATE CASCADE,
    title         TEXT        NOT NULL DEFAULT '',
    course_code   TEXT        NOT NULL DEFAULT '',   -- natural key into kb.catalogue_course / kb.course
    topic_id      TEXT        NOT NULL DEFAULT '',   -- natural key into kb.topic / kb.workbook_topic
    skill_id      TEXT        NOT NULL DEFAULT '',   -- natural key into kb.skill / kb.noncourse_skill / kb.course_skill
    model         TEXT        NOT NULL,
    sources       JSONB       NOT NULL DEFAULT '[]'::jsonb,  -- [{file_name, local_path, file_sha256, byte_size}]
    warnings      JSONB       NOT NULL DEFAULT '[]'::jsonb,  -- ["..."]
    generated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    origin        TEXT        NOT NULL DEFAULT 'engine',
    extra         JSONB       NOT NULL DEFAULT '{}'::jsonb,
    version       INTEGER     NOT NULL DEFAULT 1,
    valid_from    TIMESTAMPTZ NOT NULL DEFAULT now(),
    invalid_at    TIMESTAMPTZ
);

CREATE TABLE student.flashcard (
    deck_id         TEXT        NOT NULL REFERENCES student.flashcard_deck(deck_id) ON UPDATE CASCADE,
    card_id         TEXT        NOT NULL,
    student_id      TEXT        NOT NULL REFERENCES student.student(student_id) ON UPDATE CASCADE,
    position        INTEGER     NOT NULL,
    question        TEXT        NOT NULL,
    answer          TEXT        NOT NULL,
    answer_is_list  BOOLEAN     NOT NULL DEFAULT FALSE,
    type            TEXT        NOT NULL DEFAULT 'basic'
                    CHECK (type IN ('basic', 'definition', 'cloze', 'list')),
    difficulty      TEXT        NOT NULL DEFAULT 'medium'
                    CHECK (difficulty IN ('easy', 'medium', 'hard')),
    topic           TEXT        NOT NULL DEFAULT '',
    topic_id        TEXT        NOT NULL DEFAULT '',
    skill_id        TEXT        NOT NULL DEFAULT '',
    tags            JSONB       NOT NULL DEFAULT '[]'::jsonb,
    source_file     TEXT        NOT NULL DEFAULT '',
    location        TEXT        NOT NULL DEFAULT '',
    origin          TEXT        NOT NULL DEFAULT 'engine',
    extra           JSONB       NOT NULL DEFAULT '{}'::jsonb,
    version         INTEGER     NOT NULL DEFAULT 1,
    valid_from      TIMESTAMPTZ NOT NULL DEFAULT now(),
    invalid_at      TIMESTAMPTZ,
    PRIMARY KEY (deck_id, card_id),
    UNIQUE (deck_id, position)
);

CREATE INDEX flashcard_deck_student ON student.flashcard_deck (student_id, generated_at DESC);
CREATE INDEX flashcard_student_topic ON student.flashcard (student_id, topic);
CREATE INDEX flashcard_deck_topic ON student.flashcard (deck_id, topic);
CREATE INDEX flashcard_tags_gin ON student.flashcard USING gin (tags);

SELECT admin.enable_history('student', t) FROM unnest(ARRAY['flashcard_deck', 'flashcard']) AS t;
```

Deleting or regenerating a deck sets `invalid_at = now()` (bi-temporal soft delete) rather than hard-deleting rows, and `admin.enable_history` preserves every prior edit in `student.flashcard_deck_history` and `student.flashcard_history`.

### Saving decks

Nothing is written to a database unless you ask for it. Install the driver, apply the migration to the platform database (it needs `0001_kb_and_student.sql` first), and set the connection:

```bash
pip install -e ".[db]"
psql "$FLASHCARD_DATABASE_URL" -v ON_ERROR_STOP=1 -1 -f flashcards/migrations/0019_flashcards.sql
```

The SQL file is [`flashcards/migrations/0019_flashcards.sql`](flashcards/migrations/0019_flashcards.sql). It can instead be copied into the platform's `backend/migrations/` so that its migration runner applies it. Use only one of the two methods on a database, because the runner would try to create the tables again.

```bash
# Command line: the student must already exist in student.student
flashcards generate notes.pdf --student-id S1024 --title "Thermodynamics" --course-code ESO201
flashcards generate notes.pdf --student-id S1024 --replaces <old_deck_id>   # regenerate
```

The web API (`/api/generate` and `/api/jobs`) accepts the form fields `student_id`, `title`, `course_code`, `topic_id`, `skill_id` and `replaces`, and the result then includes `deck_id`. The web page and the Streamlit app do not send them. (The web API is part of `flashcards/web/`, which is excluded from the repository: see [Web UI](#%EF%B8%8F-web-ui-local-testing-only).) If saving fails after generation, the API still returns the cards, without `deck_id` and with a warning.

```python
from pathlib import Path
from flashcards import FlashcardGenerator, store

data = Path("notes.pdf").read_bytes()
deck = FlashcardGenerator(save_latest=False).generate_from_bytes(data, "notes.pdf")
deck_id = store.save_deck(deck, "S1024", [("notes.pdf", data)], title="Week 1")

store.list_decks("S1024")
store.load_deck(deck_id, "S1024")
store.delete_deck(deck_id, "S1024")   # soft delete; uploaded files are kept
```

When several files could share a name, pass the names through `store.unique_names` and use the results as the document names, so each card's `source_file` matches one file.

- Regenerating creates a new deck with a new `deck_id`; `replaces` soft-deletes the old one in the same transaction.
- A card's `topic_id` and `skill_id` are left empty: the app does not match topics to the knowledge base.
- `local_path` is always written as `flashcards/uploads/...`. Use `store.resolve_local_path` to find the file. `FLASHCARD_UPLOAD_DIR` moves the folder; set it if the package is not installed in editable mode.
- **There is no login or access control.** Anyone who can reach the web API can save decks under any `student_id`. Put authentication in front of it, and set `student_id` from the signed-in user, before exposing it.
- The command line, web API and Streamlit app still replace `flashcards.json` (see [Latest Deck](#-latest-deck)) with the latest deck, including a student's. On a shared server, anyone can read it from `/api/sample`.

### Database tests

These are skipped unless you point them at a throwaway Postgres server, using a user that may create databases:

```bash
FLASHCARD_TEST_DATABASE_URL=postgresql://user:password@127.0.0.1:5433/postgres \
FLASHCARD_BASE_MIGRATION=/path/to/backend/migrations/0001_kb_and_student.sql \
python -m unittest tests.test_store
```

---

## 🧪 Running Tests

From this folder:

```bash
python -m unittest discover -s tests -p "test_*.py"
```

Several test files also test the web UI, so they fail to load if `flashcards/web/` is missing. The full suite can take many minutes.

---

## 🩺 Troubleshooting

| Problem | What to try |
|-|-|
| `No flashcards could be generated` | Read the first problem in the message. Check the model name and API key. |
| `<model> cannot see images` | Choose a model that reads images with `--vision-model` or `vision_model`. |
| `The model is busy` or `Rate limit reached` | The app waits and retries. Free tiers can be slow. Daily limits fail straight away. |
| `the page transcription was cut off` | That page falls back to local extraction. A scan with no text layer goes to the card model as an image. Check its cards. |
| Scanned pages give no cards | Install the `local-ocr` extra, or use `--handwritten` with a model that reads images. |
| Equations or handwriting are wrong | Try `--handwritten` and `--review`, then check the cards against your notes. |
| `ModuleNotFoundError: flashcards` | Install the package into the same virtual environment that runs your app. |
| `flashcards.json` keeps changing | Pass `save_latest=False`, or set `FLASHCARD_OUTPUT`. |

---

## 📄 License

MIT for this project's own code. Note that the PDF libraries it depends on, [PyMuPDF](https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright) and PyMuPDF4LLM, are **AGPL-3.0** or commercially licensed. If you distribute this app or offer it as a hosted service, check that you can meet those terms.
