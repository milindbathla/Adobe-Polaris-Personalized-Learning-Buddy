import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from starlette.testclient import TestClient

from flashcards import Flashcard, FlashcardDeck, create_flashcards
from flashcards.cli import main
from flashcards.web.app import app


def reply(question):
    choice = mock.Mock(finish_reason="stop")
    choice.message.content = json.dumps({"flashcards": [{"question": question, "answer": "a"}]})
    return mock.Mock(choices=[choice])


class LatestDeckTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.latest = self.folder / "flashcards.json"
        self.notes = self.folder / "notes.txt"
        self.notes.write_text("some notes")
        patcher = mock.patch.dict(os.environ, {"FLASHCARD_OUTPUT": str(self.latest), "FLASHCARD_OCR": "off"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.web = TestClient(app)

    def questions(self, path=None):
        return [c["question"] for c in json.loads((path or self.latest).read_text())["flashcards"]]

    def test_each_web_run_replaces_the_file(self):
        for question in ("first", "second"):
            with mock.patch("litellm.completion", return_value=reply(question)):
                r = self.web.post("/api/generate", data={"notes_text": "n", "model": "x/y", "ocr": "off"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(self.questions(), [question])
        self.assertEqual(self.web.get("/api/sample").json()["flashcards"][0]["question"], "second")

    def test_python_library_updates_it_and_can_opt_out(self):
        with mock.patch("litellm.completion", return_value=reply("sdk")):
            create_flashcards("some notes", model="x/y")
        self.assertEqual(self.questions(), ["sdk"])
        with mock.patch("litellm.completion", return_value=reply("not saved")):
            create_flashcards("some notes", model="x/y", save_latest=False)
        self.assertEqual(self.questions(), ["sdk"])

    def test_failed_run_keeps_the_previous_deck(self):
        FlashcardDeck(cards=[Flashcard("1", "keep me", "a")]).save_latest()
        with mock.patch("litellm.completion", return_value=reply("")):
            main([str(self.notes), "-m", "x/y", "--retries", "0"])
        self.assertEqual(self.questions(), ["keep me"])

    def test_cli_updates_it_even_with_another_output(self):
        other = self.folder / "other.json"
        with mock.patch("litellm.completion", return_value=reply("cli")):
            self.assertEqual(main([str(self.notes), "-m", "x/y", "-o", str(other)]), 0)
        self.assertEqual((self.questions(), self.questions(other)), (["cli"], ["cli"]))

    def test_other_formats_never_overwrite_the_json(self):
        export = self.folder / "deck.tsv"
        with mock.patch("litellm.completion", return_value=reply("anki")):
            main([str(self.notes), "-m", "x/y", "--format", "anki", "-o", str(export)])
            main([str(self.notes), "-m", "x/y", "--format", "anki", "-o", str(self.latest)])
        self.assertEqual(self.questions(), ["anki"])
        self.assertTrue(export.read_text().startswith("anki\t"))

    def test_broken_file_is_reported_not_hidden(self):
        self.latest.write_text('{"flashcards": []}%')
        r = self.web.get("/api/sample")
        self.assertEqual(r.status_code, 422)
        self.assertIn("cannot be read", r.json()["detail"])


if __name__ == "__main__":
    unittest.main()
