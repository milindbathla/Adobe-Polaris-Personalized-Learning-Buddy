import io
import os
import tempfile
import unittest
from unittest import mock

import docx
import litellm
import pymupdf
from PIL import Image
from starlette.testclient import TestClient

from flashcards import Flashcard, FlashcardDeck, FlashcardGenerator, chunk_document, export_deck_to_html
from flashcards.extractors import extract_from_bytes
from flashcards.generator import GenerationError, parse_json_response
from flashcards.oxr import OCRPage, OXRClient, OXRError, blocks_to_markdown, resolve_url
from flashcards.web.app import app


def make_pdf() -> bytes:
    """Page 1: plain text. Page 2: a scan (image only). Page 3: blank."""
    doc = pymupdf.open()
    doc.new_page().insert_textbox((60, 60, 540, 400), "Plain prose about supply and demand in markets. " * 5)
    scan = doc.new_page()
    buf = io.BytesIO()
    Image.new("RGB", (800, 1000), "gray").save(buf, "PNG")
    scan.insert_image(scan.rect, stream=buf.getvalue())
    doc.new_page()
    return doc.tobytes()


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


def client(**kwargs):
    return OXRClient("http://oxr.test:8000", use_cache=False, retries=0, **kwargs)


class OXRTests(unittest.TestCase):
    def test_resolve_url(self):
        self.assertIsNone(resolve_url("off"))
        self.assertIsNone(resolve_url(None))
        self.assertEqual(resolve_url("free"), "https://free-oxr.somark.ai/api/v1")
        self.assertEqual(resolve_url("http://h:8000/"), "http://h:8000/v1")
        with self.assertRaises(ValueError):
            resolve_url("fre")

    def test_off_by_default(self):
        with mock.patch.dict(os.environ, {"FLASHCARD_OXR": ""}):
            self.assertIsNone(OXRClient.from_setting())

    def test_blocks_to_markdown(self):
        md = blocks_to_markdown([
            {"idx": 1, "type": "Formula", "content": "$$E=mc^2$$"},
            {"idx": 0, "type": "Title", "content": "Energy"},
            {"idx": 2, "type": "Page-footer", "content": "7"},
        ])
        self.assertEqual(md, "# Energy\n\n$$\nE=mc^2\n$$")

    def test_response_parsing_and_error_code(self):
        ok = {"code": 0, "data": {"result": {"outputs": {"json": {"pages": [
            {"page_num": 0, "page_size": {"w": 10, "h": 10}, "blocks": [
                {"idx": 0, "type": "Text", "content": "hello"},
                {"idx": 1, "type": "Picture", "content": "", "bbox": [0, 0, 5, 10]},
            ]}]}}}}}
        with mock.patch("httpx.post", return_value=mock.Mock(status_code=200, json=lambda: ok)) as post:
            page = client().parse(b"x", "Jane Doe transcript.pdf", expected_pages=1)[0]
        self.assertEqual((page.text, page.figure_area), ("hello", 0.5))
        self.assertEqual(post.call_args.kwargs["files"]["file"][0], "document.pdf")
        bad = mock.Mock(status_code=200, json=lambda: {"code": 1137, "message": "boom"})
        with mock.patch("httpx.post", return_value=bad), self.assertRaises(OXRError):
            client().parse(b"x", "a.pdf")

    def test_auto_mode_sends_only_pages_that_need_it(self):
        ocr = client()
        with mock.patch.object(ocr, "parse", return_value=[OCRPage("Recognized scanned text about GDP. " * 3)]) as parse:
            doc = extract_from_bytes(make_pdf(), "n.pdf", ocr)
        self.assertEqual(parse.call_args.kwargs["expected_pages"], 1)
        self.assertEqual([s.label for s in doc.segments], ["page 1", "page 2"])
        self.assertIn("Recognized", doc.segments[1].text)
        self.assertFalse(doc.segments[1].has_image)

    def test_failure_falls_back_to_page_image_and_warns(self):
        ocr = client()
        with mock.patch.object(ocr, "parse", side_effect=OXRError("down")):
            doc = extract_from_bytes(make_pdf(), "n.pdf", ocr)
        self.assertTrue(doc.segments[1].has_image)
        self.assertIn("OXR failed", doc.warnings[0])

    def test_mixed_text_and_picture_page_keeps_picture(self):
        pdf = pymupdf.open(stream=make_pdf(), filetype="pdf")
        pdf[1].insert_text((50, 30), "A header long enough to look like a real text layer on this page")
        doc = extract_from_bytes(pdf.tobytes(), "n.pdf")
        self.assertTrue(doc.segments[1].has_image)

    def test_cache_avoids_second_upload(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            ocr = OXRClient("http://oxr.test", use_cache=True)
            ocr.cache_dir = __import__("pathlib").Path(tmp)
            data = make_pdf()
            with mock.patch.object(ocr, "parse", return_value=[OCRPage("Recognized text " * 5)]) as parse:
                extract_from_bytes(data, "n.pdf", ocr)
                extract_from_bytes(data, "n.pdf", ocr)
            self.assertEqual(parse.call_count, 1)

    def test_docx_order_and_embedded_picture(self):
        d, pic, out = docx.Document(), io.BytesIO(), io.BytesIO()
        Image.new("RGB", (400, 300), "blue").save(pic, "PNG")
        pic.seek(0)
        d.add_paragraph("before")
        d.add_table(rows=1, cols=1).cell(0, 0).text = "cell"
        d.add_paragraph("after")
        d.add_picture(pic)
        d.save(out)
        doc = extract_from_bytes(out.getvalue(), "n.docx")
        text = doc.segments[0].text
        self.assertLess(text.index("cell"), text.index("after"))
        self.assertEqual(doc.image_count, 1)

    def test_other_image_formats_are_converted(self):
        buf = io.BytesIO()
        Image.new("RGB", (4000, 3000), "white").save(buf, "BMP")
        seg = extract_from_bytes(buf.getvalue(), "photo.bmp").segments[0]
        self.assertEqual(seg.image_mime, "image/png")


class RegressionTests(unittest.TestCase):
    def test_latex_survives_json(self):
        raw = r'{"flashcards":[{"question":"q","answer":"$\frac{1}{2}\theta \alpha \beta \neq \nabla \\mu$\nThe end"}]}'
        answer = parse_json_response(raw)[0]["answer"]
        self.assertEqual(answer, "$\\frac{1}{2}\\theta \\alpha \\beta \\neq \\nabla \\mu$\nThe end")

    def test_non_latin_and_symbol_cards_are_kept(self):
        questions = ["भारत की राजधानी क्या है?", "什么是光合作用？", "What is x + y?", "What is x - y?", "what is  x - y"]
        deck = FlashcardGenerator(model="x/y", ocr_engine="off")._finalize_cards([{"question": q, "answer": "a"} for q in questions], [])
        self.assertEqual(len(deck), 4)

    def test_card_fields_are_normalized(self):
        card = Flashcard.from_dict({"question": "q", "answer": "a", "tags": "gdp, macro", "type": "cloze", "difficulty": "HARD"})
        self.assertEqual((card.tags, card.type, card.difficulty), (["gdp", "macro"], "basic", "hard"))

    def test_exports_escape_content(self):
        deck = FlashcardDeck(cards=[Flashcard("1", "</script><img src=x>", r"$a<b$ costs \$5")])
        self.assertNotIn("</script><img", export_deck_to_html(deck))
        self.assertIn(r"\(\$80\) and $100 or ($5) and $9", FlashcardDeck(
            cards=[Flashcard("2", r"$\$80$ and \$100 or ($5) and $9", "a")]).to_anki_tsv())
        tsv = deck.to_anki_tsv()
        self.assertIn(r"\(a&lt;b\) costs $5", tsv)

    def test_total_failure_raises(self):
        gen = FlashcardGenerator(model="x/y", retries=0, ocr_engine="off")
        with mock.patch("litellm.completion", side_effect=RuntimeError("down")), self.assertRaises(GenerationError):
            gen.generate_from_text("notes")

    def test_truncated_reply_keeps_complete_cards(self):
        gen = FlashcardGenerator(model="x/y", ocr_engine="off")
        cut = '{"flashcards":[{"question":"a","answer":"b"},{"question":"c","ans'
        with mock.patch("litellm.completion", return_value=reply(cut, "length")):
            deck = gen.generate_from_text("short notes")
        self.assertEqual(len(deck), 1)
        self.assertIn("max_tokens", deck.warnings[0])

    def test_unrelated_bad_request_does_not_drop_images(self):
        gen = FlashcardGenerator(model="x/y", ocr_engine="off", retries=0)
        buf = io.BytesIO()
        Image.new("RGB", (300, 300)).save(buf, "PNG")
        error = litellm.BadRequestError("invalid parameter: temperature", "x/y", "x")
        with mock.patch("litellm.completion", side_effect=error), self.assertRaises(GenerationError):
            gen.generate_from_bytes(buf.getvalue(), "a.png")
        self.assertFalse(gen._no_vision_models)

    def test_text_only_model_on_a_scan_is_an_error_not_an_empty_deck(self):
        gen = FlashcardGenerator(model="x/y", ocr_engine="off")
        buf = io.BytesIO()
        Image.new("RGB", (300, 300)).save(buf, "PNG")
        error = litellm.BadRequestError("messages[1].content must be a string", "x/y", "x")
        with mock.patch("litellm.completion", side_effect=error), self.assertRaises(GenerationError):
            gen.generate_from_bytes(buf.getvalue(), "scan.png")

    def test_mistyped_path_is_an_error(self):
        with self.assertRaises(FileNotFoundError):
            FlashcardGenerator(model="x/y", ocr_engine="off").generate("lectur_typo.pdf")

    def test_card_location_comes_from_chunk_labels(self):
        gen = FlashcardGenerator(model="x/y", ocr_engine="off")
        cards = '{"flashcards":[{"question":"a","answer":"b","location":"[page 2]"},{"question":"c","answer":"d","location":"page 99"}]}'
        with mock.patch("litellm.completion", return_value=reply(cards)):
            deck = gen.generate_from_documents([extract_from_bytes(make_pdf(), "n.pdf")])
        self.assertEqual([c.location for c in deck], ["page 2", "page 1 – page 2"])

    def test_chunker_respects_limits(self):
        doc = extract_from_bytes(("word " * 5000).encode(), "a.txt")
        self.assertTrue(all(len(c.text) <= 1100 for c in chunk_document(doc, max_chars=1000)))

    def test_web_security(self):
        web = TestClient(app)
        r = web.post("/api/generate", data={"notes_text": "x"}, headers={"origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)
        r = web.post("/api/generate", data={"notes_text": "x", "ocr": "http://169.254.169.254"})
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
