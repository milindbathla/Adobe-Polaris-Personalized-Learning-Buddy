import io
import os
import tempfile
import time
import unittest
from unittest import mock

import pymupdf
from PIL import Image, ImageDraw, ImageFont
from starlette.testclient import TestClient

from flashcards import FlashcardGenerator
from flashcards.extractors import extract_from_bytes
from flashcards.ocr import (LocalEngine, MistralEngine, OCRPage, VisionEngine, create_engine,
                            local_available)
from flashcards.quality import card_problem
from flashcards.web.app import app


def setUpModule():
    folder = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(folder.cleanup)
    output = mock.patch.dict(os.environ, {"FLASHCARD_OUTPUT": os.path.join(folder.name, "deck.json")})
    output.start()
    unittest.addModuleCleanup(output.stop)
    # Treat fake model names as vision-capable, so no probe request consumes a mocked reply.
    patcher = mock.patch("litellm.supports_vision", return_value=True)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


def reply(content, finish="stop"):
    choice = mock.Mock(finish_reason=finish)
    choice.message.content = content
    return mock.Mock(choices=[choice])


def scan_pdf(header: str = "") -> bytes:
    image = Image.new("RGB", (1200, 1600), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=48)
    draw.text((80, 200), "Photosynthesis converts light energy", fill="black", font=font)
    draw.text((80, 300), "into chemical energy.", fill="black", font=font)
    buf = io.BytesIO()
    image.save(buf, "PNG")
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(page.rect, stream=buf.getvalue())
    if header:
        page.insert_text((40, 20), header)
    return doc.tobytes()


class SelectionTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"FLASHCARD_OCR": "", "FLASHCARD_OXR": "",
                                               "FLASHCARD_OCR_MODE": "", "FLASHCARD_VISION_MODEL": ""})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_default_never_uploads(self):
        engine = create_engine()
        self.assertTrue(engine is None or not engine.remote)

    def test_choices(self):
        self.assertEqual(create_engine(oxr="free").name, "oxr")
        self.assertNotEqual(getattr(create_engine(oxr="off"), "name", None), "oxr")
        self.assertIsNone(create_engine("off"))
        with self.assertRaises(ValueError):
            create_engine("magic")

    def test_handwritten_reads_every_page_with_vision(self):
        engine = create_engine(handwritten=True, model="openai/a", api_key="k")
        self.assertEqual((engine.name, engine.mode, engine.api_key), ("vision", "always", "k"))

    def test_api_key_is_not_sent_to_another_provider(self):
        engine = create_engine("vision", model="groq/a", api_key="secret", vision_model="gemini/b")
        self.assertIsNone(engine.api_key)


class VisionAndMistralTests(unittest.TestCase):
    def test_vision_transcribes_a_scan_for_text_only_models(self):
        engine = VisionEngine("x/vision", use_cache=False)
        with mock.patch("litellm.completion", return_value=reply("```markdown\n# Cells\n$a^2$ " + "word " * 20 + "\n```")):
            doc = extract_from_bytes(scan_pdf(), "n.pdf", engine)
        self.assertTrue(doc.segments[0].text.startswith("# Cells"))
        self.assertFalse(doc.segments[0].has_image)

    def test_cut_off_transcription_falls_back_to_the_image(self):
        engine = VisionEngine("x/vision", use_cache=False, retries=0)
        with mock.patch("litellm.completion", return_value=reply("half", "length")):
            doc = extract_from_bytes(scan_pdf(), "n.pdf", engine)
        self.assertTrue(doc.segments[0].has_image)
        self.assertIn("cut off", doc.warnings[0])

    def test_bad_key_stops_after_one_request(self):
        import litellm

        pdf = pymupdf.open(stream=scan_pdf(), filetype="pdf")
        for _ in range(5):
            pdf.insert_pdf(pymupdf.open(stream=scan_pdf(), filetype="pdf"))
        engine = VisionEngine("x/vision", use_cache=False, workers=1)
        error = litellm.AuthenticationError("bad key", "x", "x/vision")
        with mock.patch("litellm.completion", side_effect=error) as call:
            doc = extract_from_bytes(pdf.tobytes(), "n.pdf", engine)
        self.assertEqual((call.call_count, len(doc.warnings), doc.image_count), (1, 1, 6))

    def test_mistral_response_is_converted(self):
        from litellm.llms.base_llm.ocr.transformation import OCRResponse

        response = OCRResponse(model="m", pages=[{
            "index": 0, "markdown": "# Hi ![img-0.jpeg](img-0.jpeg)",
            "dimensions": {"width": 100, "height": 100, "dpi": 72},
            "images": [{"id": "img-0.jpeg", "top_left_x": 0, "top_left_y": 0,
                        "bottom_right_x": 50, "bottom_right_y": 100}],
        }])
        with mock.patch("litellm.ocr", return_value=response) as call:
            page = MistralEngine(api_key="k", use_cache=False).parse(b"%PDF", "a.pdf", 1)[0]
        self.assertEqual((page.text, page.figure_area), ("# Hi", 0.5))
        self.assertEqual(call.call_args.kwargs["document"]["type"], "document_url")


@unittest.skipUnless(local_available(), "rapidocr is not installed")
class LocalOCRTests(unittest.TestCase):
    def test_reads_a_printed_scan_and_keeps_the_picture(self):
        doc = extract_from_bytes(scan_pdf(), "n.pdf", LocalEngine(use_cache=False))
        segment = doc.segments[0]
        self.assertIn("photosynthesis", segment.text.lower().replace(" ", ""))
        self.assertTrue(segment.has_image)

    def test_does_not_replace_a_good_text_layer(self):
        pdf = pymupdf.open()
        pdf.new_page().insert_textbox((60, 60, 540, 400), "Ordinary typed prose about markets. " * 8)
        engine = LocalEngine(use_cache=False, mode="always")
        with mock.patch.object(engine, "parse") as parse:
            extract_from_bytes(pdf.tobytes(), "n.pdf", engine)
        parse.assert_not_called()

    def test_low_confidence_warns(self):
        engine = LocalEngine(use_cache=False)
        with mock.patch.object(engine, "parse", return_value=[OCRPage("scrawl " * 10, confidence=0.4)]):
            doc = extract_from_bytes(scan_pdf(), "n.pdf", engine)
        self.assertIn("hard to read", doc.warnings[0])


class ImageSupportTests(unittest.TestCase):
    def probe(self, answer):
        """answer: text to reply with, or None to echo the number that was drawn."""
        from flashcards import ocr

        ocr._sight.clear()
        self.addCleanup(ocr._sight.clear)
        with mock.patch("litellm.supports_vision", return_value=False), \
             mock.patch("secrets.randbelow", return_value=23456), \
             mock.patch("litellm.completion", return_value=reply(answer or "123456")):
            return ocr.model_sees_images("x/unknown")

    def test_probe(self):
        self.assertTrue(self.probe(None))
        self.assertFalse(self.probe("NO IMAGE"))

    def test_silently_dropped_images_are_reported(self):
        gen = FlashcardGenerator(model="x/blind", ocr_engine="off", retries=0)
        with mock.patch("flashcards.generator.model_sees_images", return_value=False), \
             mock.patch("litellm.completion") as call:
            with self.assertRaisesRegex(Exception, "cannot read images"):
                gen.generate_from_bytes(scan_pdf(), "scan.pdf")
        call.assert_not_called()

    def test_blind_model_never_transcribes(self):
        engine = VisionEngine("x/blind", use_cache=False)
        with mock.patch("flashcards.ocr.model_sees_images", return_value=False), \
             mock.patch("litellm.completion") as call:
            doc = extract_from_bytes(scan_pdf(), "n.pdf", engine)
        call.assert_not_called()
        self.assertIn("cannot see images", doc.warnings[0])


class QualityTests(unittest.TestCase):
    def test_filter(self):
        bad = ["According to the notes, what is GDP?", "What does the figure above show?",
               "What are the costs shown below?",
               "In the example provided, why is GDP 200?"]
        for question in bad:
            self.assertIsNotNone(card_problem({"question": question, "answer": "x"}), question)
        good = ["What does a supply and demand graph show?", "In the lecture hall problem, what is optimised?",
                "Which area lies below the demand curve and above the price?"]
        for question in good:
            self.assertIsNone(card_problem({"question": question, "answer": "x"}), question)

    def run_review(self, review_reply):
        gen = FlashcardGenerator(model="x/y", ocr_engine="off", review=True, retries=0)
        draft = '{"flashcards":[{"question":"a","answer":"wrong"},{"question":"b","answer":"2"}]}'
        with mock.patch("litellm.completion", side_effect=[reply(draft), review_reply]):
            return gen.generate_from_text("notes")

    def test_review_applies_fixes(self):
        deck = self.run_review(reply('{"flashcards":[{"question":"a","answer":"right"},{"question":"b","answer":"2"}]}'))
        self.assertEqual(deck[0].answer, "right")

    def test_bad_review_keeps_original_cards(self):
        deck = self.run_review(reply('{"flashcards":[]}'))
        self.assertEqual((len(deck), deck[0].answer), (2, "wrong"))
        self.assertIn("unreviewed", deck.warnings[0])


class JobTests(unittest.TestCase):
    def wait(self, web, job_id):
        for _ in range(200):
            job = web.get(f"/api/jobs/{job_id}").json()
            if job["status"] in ("done", "error"):
                return job
            time.sleep(0.02)
        self.fail("job did not finish")

    def test_job_success_and_failure(self):
        web = TestClient(app)
        form = {"notes_text": "notes", "model": "x/y", "ocr": "off"}
        with mock.patch("litellm.completion", return_value=reply('{"flashcards":[{"question":"q","answer":"a"}]}')):
            r = web.post("/api/jobs", data=form)
            self.assertEqual(r.status_code, 202)
            job = self.wait(web, r.json()["id"])
        self.assertEqual((job["status"], job["result"]["total_cards"]), ("done", 1))
        with mock.patch("litellm.completion", return_value=reply("not json")):
            job = self.wait(web, web.post("/api/jobs", data=form).json()["id"])
        self.assertEqual(job["status"], "error")
        self.assertEqual(web.get("/api/jobs/nope").status_code, 404)

    def test_validation(self):
        web = TestClient(app)
        self.assertEqual(web.post("/api/jobs", data={"ocr": "off"}).status_code, 400)
        self.assertEqual(web.post("/api/generate", data={"notes_text": "x", "ocr": "zzz"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
