import os
import tempfile
from unittest import mock
import unittest
from starlette.testclient import TestClient

from flashcards import (
    Flashcard,
    FlashcardDeck,
    extract_from_text,
    extract_from_bytes,
    chunk_document,
    export_deck_to_html,
)
from flashcards.web.app import app


def setUpModule():
    folder = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(folder.cleanup)
    output = mock.patch.dict(os.environ, {"FLASHCARD_OUTPUT": os.path.join(folder.name, "deck.json")})
    output.start()
    unittest.addModuleCleanup(output.stop)


class FlashcardsTestCase(unittest.TestCase):
    def test_flashcard_model(self):
        card = Flashcard(
            id="c1",
            question="What is 2+2?",
            answer="4",
            type="basic",
            topic="Math",
            difficulty="easy",
            tags=["math", "addition"],
            source="test.txt",
            location="p. 1",
        )
        self.assertEqual(card.answer_text, "4")
        d = card.to_dict()
        self.assertEqual(d["id"], "c1")
        self.assertEqual(d["question"], "What is 2+2?")

        # Reconstruct from dict
        c2 = Flashcard.from_dict(d)
        self.assertEqual(c2.id, card.id)
        self.assertEqual(c2.question, card.question)
        self.assertEqual(c2.answer, card.answer)

    def test_deck_filtering_and_export(self):
        card1 = Flashcard(id="1", question="Q1", answer="A1", topic="Topic A", difficulty="easy", type="basic")
        card2 = Flashcard(id="2", question="Q2", answer="A2", topic="Topic B", difficulty="hard", type="definition")
        deck = FlashcardDeck(cards=[card1, card2], model="test-model")

        self.assertEqual(len(deck), 2)
        self.assertEqual(deck.topics, ["Topic A", "Topic B"])
        self.assertEqual(deck.difficulties, ["easy", "hard"])

        # Filter by topic
        filt_a = deck.filter(topic="Topic A")
        self.assertEqual(len(filt_a), 1)
        self.assertEqual(filt_a[0].id, "1")

        # Filter by difficulty
        filt_hard = deck.filter(difficulty="hard")
        self.assertEqual(len(filt_hard), 1)
        self.assertEqual(filt_hard[0].id, "2")

        # Filter by search
        filt_search = deck.filter(search="Q1")
        self.assertEqual(len(filt_search), 1)
        self.assertEqual(filt_search[0].id, "1")

        # Exports
        json_str = deck.to_json()
        self.assertIn('"total_cards": 2', json_str)

        csv_str = deck.to_csv()
        self.assertTrue("Question" in csv_str and "Answer" in csv_str)

        anki_str = deck.to_anki_tsv()
        self.assertIn("Q1\tA1\tTopic_A", anki_str)

        md_str = deck.to_markdown()
        self.assertIn("### Card 1: Q1", md_str)

        html_str = export_deck_to_html(deck)
        self.assertIn("<!DOCTYPE html>", html_str)

    def test_text_extractor_and_chunker(self):
        doc = extract_from_text("Segment 1 notes.\n\nSegment 2 notes.", name="my_notes.txt")
        self.assertEqual(doc.name, "my_notes.txt")
        self.assertEqual(len(doc.segments), 1)
        self.assertGreater(doc.total_characters, 0)

        chunks = chunk_document(doc, max_chars=100)
        self.assertGreaterEqual(len(chunks), 1)
        self.assertEqual(chunks[0].source, "my_notes.txt")

    def test_bytes_extractor(self):
        text_data = b"Artificial Intelligence is the simulation of human intelligence."
        doc = extract_from_bytes(text_data, "ai_intro.txt")
        self.assertEqual(doc.name, "ai_intro.txt")
        self.assertIn("simulation of human intelligence", doc.preview_text)

    def test_fastapi_endpoints(self):
        client = TestClient(app)

        # Health
        r = client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "ok")

        # Models
        r = client.get("/api/models")
        self.assertEqual(r.status_code, 200)
        self.assertIn("models", r.json())

        # Sample
        r = client.get("/api/sample")
        self.assertEqual(r.status_code, 200)
        sample_data = r.json()
        self.assertIn("flashcards", sample_data)

        # Export API
        r = client.post("/api/export?format=csv", json=sample_data)
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/csv", r.headers["content-type"])

        r = client.post("/api/export?format=anki", json=sample_data)
        self.assertEqual(r.status_code, 200)

        r = client.post("/api/export?format=json", json=sample_data)
        self.assertEqual(r.status_code, 200)

        # Index HTML
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("<title>", r.text)


if __name__ == "__main__":
    unittest.main()
