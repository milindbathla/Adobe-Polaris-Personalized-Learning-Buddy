"""Database tests. Skipped unless FLASHCARD_TEST_DATABASE_URL points at a throwaway Postgres server."""

import hashlib
import json
import os
import tempfile
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit, urlunsplit

from starlette.testclient import TestClient

from flashcards import Flashcard, FlashcardDeck, FlashcardGenerator, store
from flashcards.cli import main
from flashcards.web.app import app

ROOT = Path(__file__).resolve().parents[1]
SERVER = os.environ.get("FLASHCARD_TEST_DATABASE_URL")
BASE = Path(os.environ.get("FLASHCARD_BASE_MIGRATION")
            or ROOT.parent / "last_ps/backend/migrations/0001_kb_and_student.sql")


class NameTests(unittest.TestCase):
    def test_names_are_safe_and_unique(self):
        self.assertEqual(
            store.unique_names(["../../etc/passwd", "a\\b\\Notes.pdf", "notes.pdf", "..", ""]),
            ["passwd", "Notes.pdf", "notes (2).pdf", "upload", "upload (2)"],
        )
        long = store.unique_names(["é" * 300 + ".pdf"])[0]
        self.assertTrue(long.endswith(".pdf") and len(long.encode()) <= store.MAX_NAME_BYTES)

    def test_paths_cannot_leave_the_upload_folder(self):
        for bad in ("flashcards/uploads/../../secret", "/etc/passwd", "elsewhere/x"):
            with self.assertRaises(store.StoreError):
                store.resolve_local_path(bad)

    def test_ids_that_are_not_folder_names_are_rejected(self):
        for bad in ("", "..", "a/b", ".hidden"):
            with self.assertRaises(store.StoreError):
                store.save_deck(FlashcardDeck(), bad, [])

    def test_generated_at_comes_from_the_clock(self):
        moment = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        generator = FlashcardGenerator(model="x/y", ocr_engine="off", clock=lambda: moment)
        self.assertEqual(generator._finalize_cards([], []).generated_at, "2026-01-02T03:04:05+00:00")


def reply(*cards):
    choice = mock.Mock(finish_reason="stop")
    choice.message.content = json.dumps({"flashcards": list(cards)})
    return mock.Mock(choices=[choice])


@unittest.skipUnless(SERVER and BASE.is_file(), "no test database configured")
class DatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg

        name = "fc_test_" + uuid.uuid4().hex[:12]
        with psycopg.connect(SERVER, autocommit=True) as conn:
            conn.execute(f"CREATE DATABASE {name}")
        self.addCleanup(self._drop, name)
        self.url = urlunsplit(urlsplit(SERVER)._replace(path="/" + name))
        self.sql(BASE.read_text())
        self.sql((ROOT / "flashcards/migrations/0019_flashcards.sql").read_text())
        for student in ("S1", "S2"):
            self.sql("INSERT INTO student.student (student_id, programme_id, current_year, current_term) "
                     "VALUES (%s, 'p', 1, 'ODD')", (student,))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        env = {
            "FLASHCARD_DATABASE_URL": self.url, "FLASHCARD_UPLOAD_DIR": str(self.folder / "uploads"),
            "FLASHCARD_OUTPUT": str(self.folder / "latest.json"), "FLASHCARD_OCR": "off",
        }
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _drop(self, name):
        import psycopg

        with psycopg.connect(SERVER, autocommit=True) as conn:
            conn.execute(f"DROP DATABASE {name} WITH (FORCE)")

    def sql(self, query, params=None):
        import psycopg

        with psycopg.connect(self.url, autocommit=True) as conn:
            cursor = conn.execute(query, params)
            return cursor.fetchall() if cursor.description else None

    def deck(self):
        return FlashcardDeck(
            cards=[
                Flashcard("c1", "Q1\x00?", ["x", "y"], type="list", tags=["a", "a", "b"],
                          source="n.txt", location="page 1"),
                Flashcard("c2", "Q2?", "[not a list]", source="n.txt"),
            ],
            model="x/y", warnings=["page 4 blurry"],
        )

    def stored_files(self):
        return sorted(p.name for p in self.folder.glob("uploads/**/*") if p.is_file())

    def test_round_trip(self):
        deck_id = store.save_deck(self.deck(), "S1", [("n.txt", b"notes")], title="T", course_code="C1")
        loaded = store.load_deck(deck_id, "S1")
        self.assertEqual([c.answer for c in loaded], [["x", "y"], "[not a list]"])
        self.assertEqual((loaded[0].question, loaded[0].tags), ("Q1?", ["a", "b"]))
        self.assertEqual((loaded.warnings, loaded.sources), (["page 4 blurry"], [{"file": "n.txt", "cards": 2}]))
        source = self.sql("SELECT sources FROM student.flashcard_deck")[0][0][0]
        self.assertEqual(source, {
            "file_name": "n.txt", "local_path": f"flashcards/uploads/S1/{deck_id}/n.txt",
            "file_sha256": hashlib.sha256(b"notes").hexdigest(), "byte_size": 5,
        })
        self.assertEqual(store.resolve_local_path(source["local_path"]).read_bytes(), b"notes")
        self.assertEqual([(d["deck_id"], d["total_cards"]) for d in store.list_decks("S1")], [(deck_id, 2)])

    def test_students_cannot_touch_each_others_decks(self):
        deck_id = store.save_deck(self.deck(), "S1", [("n.txt", b"n")])
        with self.assertRaises(store.StoreError):
            store.load_deck(deck_id, "S2")
        self.assertFalse(store.delete_deck(deck_id, "S2"))
        with self.assertRaises(store.StoreError):
            store.save_deck(self.deck(), "S2", [("n.txt", b"n")], replaces=deck_id)
        self.assertEqual(len(store.load_deck(deck_id, "S1")), 2)

    def test_delete_is_soft_and_keeps_history(self):
        deck_id = store.save_deck(self.deck(), "S1", [("n.txt", b"n")])
        self.assertTrue(store.delete_deck(deck_id, "S1"))
        self.assertEqual(store.list_decks("S1"), [])
        self.assertEqual(self.sql("SELECT count(*), count(invalid_at), min(version) FROM student.flashcard")[0], (2, 2, 2))
        self.assertEqual(self.sql("SELECT count(*) FROM student.flashcard_history")[0][0], 2)
        self.assertEqual(self.sql("SELECT count(*) FROM student.flashcard_deck_history")[0][0], 1)
        self.assertEqual(self.stored_files(), ["n.txt"])

    def test_regenerating_replaces_the_old_deck(self):
        old = store.save_deck(self.deck(), "S1", [("n.txt", b"n")])
        new = store.save_deck(self.deck(), "S1", [("n.txt", b"n")], replaces=old)
        self.assertEqual([d["deck_id"] for d in store.list_decks("S1")], [new])

    def test_a_failed_save_leaves_nothing_behind(self):
        old = store.save_deck(self.deck(), "S1", [("n.txt", b"n")])
        broken = self.deck()
        broken.cards[1].id = "c1"  # duplicate key
        with self.assertRaises(store.StoreError):
            store.save_deck(broken, "S1", [("n.txt", b"n")], replaces=old)
        with mock.patch.object(Path, "write_bytes", side_effect=OSError("disk full")):
            with self.assertRaises(store.StoreError):
                store.save_deck(self.deck(), "S1", [("n.txt", b"n")], replaces=old)
        with self.assertRaises(store.StoreError):  # an existing folder is never overwritten or removed
            store.save_deck(self.deck(), "S1", [("n.txt", b"other")], deck_id=old)
        self.assertEqual([d["deck_id"] for d in store.list_decks("S1")], [old])
        self.assertEqual(len(list(self.folder.glob("uploads/S1/*"))), 1)
        self.assertEqual(next(self.folder.glob("uploads/S1/*/n.txt")).read_bytes(), b"n")

    def test_cli_stores_files_with_the_same_name(self):
        paths = []
        for sub in ("a", "b"):
            (self.folder / sub).mkdir()
            paths.append(self.folder / sub / "notes.txt")
            paths[-1].write_text(f"notes {sub}")
        replies = [reply({"question": "QA?", "answer": "a"}), reply({"question": "QB?", "answer": "b"})]
        with mock.patch("litellm.completion", side_effect=replies):
            self.assertEqual(main([*map(str, paths), "-m", "x/y", "--workers", "1", "--student-id", "S1"]), 0)
        self.assertEqual(self.stored_files(), ["notes (2).txt", "notes.txt"])
        cards = self.sql("SELECT source_file FROM student.flashcard ORDER BY position")
        self.assertEqual({c[0] for c in cards}, {"notes.txt", "notes (2).txt"})

    def test_web_saves_uploads_and_pasted_notes(self):
        web = TestClient(app)
        with mock.patch("litellm.completion", side_effect=[
            reply({"question": "QA?", "answer": "a"}), reply({"question": "QB?", "answer": "b"}),
        ]):
            r = web.post("/api/generate", files=[("files", ("pasted_notes.txt", b"file"))], data={
                "notes_text": "pasted", "model": "x/y", "ocr": "off", "workers": "1", "student_id": "S1",
            })
        self.assertEqual(r.status_code, 200, r.text)
        deck = store.load_deck(r.json()["deck_id"], "S1")
        self.assertEqual(sorted(s["file"] for s in deck.sources), ["pasted_notes (2).txt", "pasted_notes.txt"])
        self.assertEqual(self.stored_files(), ["pasted_notes (2).txt", "pasted_notes.txt"])

    def test_bad_requests_fail_before_any_model_call(self):
        web = TestClient(app)
        with mock.patch("litellm.completion") as model:
            for data in ({"student_id": "nobody"}, {"student_id": "S1", "replaces": "missing"}, {"title": "T"}):
                r = web.post("/api/generate", data={"notes_text": "n", "ocr": "off", **data})
                self.assertEqual(r.status_code, 400, data)
            notes = self.folder / "n.txt"
            notes.write_text("n")
            self.assertEqual(main([str(notes), "-m", "x/y", "--student-id", "nobody"]), 1)
        model.assert_not_called()


if __name__ == "__main__":
    unittest.main()
