"""Mistral OCR through OpenRouter's file-parser plugin, with the model call mocked."""
import io
import os
import types
import unittest
from unittest import mock

from PIL import Image

from flashcards.ocr import MistralEngine, OCRError

OPENROUTER = {"LLM_API_BASE": "https://openrouter.ai/api/v1", "LLM_API_KEY": "test-key", "FLASHCARD_CACHE": "off"}


def reply(*texts):
    content = [{"type": "text", "text": t} for t in ('<file name="page.pdf">', *texts, "</file>")]
    message = types.SimpleNamespace(provider_specific_fields={"annotations": [{"type": "file", "file": {"content": content}}]})
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)])


def png():
    buffer = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(buffer, "PNG")
    return buffer.getvalue()


class OpenRouterRoute(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, OPENROUTER)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("MISTRAL_API_KEY", None)

    def test_pdf_page_is_read_from_the_file_annotation(self):
        with mock.patch("litellm.completion", return_value=reply("Binary search is O(log n).")) as call:
            pages = MistralEngine().parse(b"%PDF-1.4 x", "pages.pdf", expected_pages=1)
        self.assertEqual(pages[0].text, "Binary search is O(log n).")
        sent = call.call_args.kwargs
        self.assertEqual(sent["api_base"], OPENROUTER["LLM_API_BASE"])
        self.assertEqual(sent["extra_body"], {"plugins": [{"id": "file-parser", "pdf": {"engine": "mistral-ocr"}}]})
        self.assertEqual(MistralEngine().batch_pages, 1)

    def test_an_image_is_wrapped_in_a_pdf(self):
        with mock.patch("litellm.completion", return_value=reply("hello")) as call:
            MistralEngine().parse(png(), "photo.png", expected_pages=1)
        part = call.call_args.kwargs["messages"][0]["content"][1]["file"]
        self.assertTrue(part["file_data"].startswith("data:application/pdf;base64,JVBER"))

    def test_no_annotation_is_an_error_not_an_empty_page(self):
        bare = types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(provider_specific_fields=None))])
        with mock.patch("litellm.completion", return_value=bare):
            with self.assertRaises(OCRError):
                MistralEngine(retries=0).parse(b"%PDF-1.4 x", "pages.pdf", expected_pages=1)

    def test_a_mistral_key_keeps_the_direct_route(self):
        with mock.patch.dict(os.environ, {"MISTRAL_API_KEY": "m"}):
            engine = MistralEngine()
        self.assertFalse(engine.via_openrouter)
        self.assertEqual(engine.batch_pages, 8)

    def test_without_any_key_it_says_what_is_missing(self):
        with mock.patch.dict(os.environ, {"LLM_API_BASE": "https://example.invalid"}):
            with self.assertRaises(ValueError):
                MistralEngine()


if __name__ == "__main__":
    unittest.main()
