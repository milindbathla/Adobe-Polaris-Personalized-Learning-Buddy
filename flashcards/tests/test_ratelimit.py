import os
import tempfile
import unittest
from unittest import mock

import litellm

from flashcards import FlashcardGenerator, ratelimit
from flashcards.generator import GenerationError

PER_MINUTE = ("You exceeded your current quota. limit: 16000 ... PerMinute-FreeTier "
              "Please retry in 39.430531092s.")


def limited(message):
    return litellm.RateLimitError(message, "gemini", "x/y")


def reply():
    choice = mock.Mock(finish_reason="stop")
    choice.message.content = '{"flashcards":[{"question":"q","answer":"a"}]}'
    return mock.Mock(choices=[choice])


def setUpModule():
    folder = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(folder.cleanup)
    output = mock.patch.dict(os.environ, {"FLASHCARD_OUTPUT": os.path.join(folder.name, "deck.json")})
    output.start()
    unittest.addModuleCleanup(output.stop)


class RateLimitTests(unittest.TestCase):
    def setUp(self):
        ratelimit._resume_at.clear()
        self.now = 1000.0
        self.slept = []

        def sleep(seconds):
            self.slept.append(seconds)
            self.now += seconds

        for patcher in (mock.patch("time.sleep", sleep), mock.patch("time.monotonic", lambda: self.now)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_generation(self, effects):
        gen = FlashcardGenerator(model="x/y", ocr_engine="off")
        with mock.patch("litellm.completion", side_effect=effects) as call:
            try:
                return gen.generate_from_text("notes"), call
            except GenerationError:
                return None, call

    def test_reads_the_requested_delay(self):
        self.assertAlmostEqual(ratelimit.retry_delay(PER_MINUTE, 0), 40.43, places=1)
        self.assertEqual(ratelimit.retry_delay('"retryDelay": "39s"', 0), 40)
        self.assertEqual(ratelimit.retry_delay("Please try again in 1m2.5s", 0), 63.5)
        self.assertEqual(ratelimit.retry_delay("try again in 500ms", 0), 1.5)
        self.assertEqual(ratelimit.retry_delay("slow down", 1), 30)

    def test_waits_then_succeeds(self):
        deck, call = self.run_generation([limited(PER_MINUTE)] * 4 + [reply()])
        self.assertEqual((len(deck), call.call_count, deck.warnings), (1, 5, []))
        self.assertGreater(sum(self.slept), 150)

    def test_daily_limit_fails_immediately(self):
        deck, call = self.run_generation([limited("GenerateRequestsPerDayPerModel exceeded")])
        self.assertEqual((deck, call.call_count, self.slept), (None, 1, []))

    def test_busy_server_is_waited_out_then_given_up(self):
        busy = litellm.ServiceUnavailableError("high demand", "gemini", "x/y")
        deck, call = self.run_generation([busy] * 4 + [reply()])
        self.assertEqual((len(deck), self.slept), (1, [5, 10, 20, 40]))
        self.slept.clear()
        deck, call = self.run_generation([busy] * 20)
        self.assertEqual((deck, call.call_count), (None, len(ratelimit.BUSY_DELAYS) + 1))

    def test_gives_up_eventually(self):
        deck, call = self.run_generation([limited(PER_MINUTE)] * 50)
        self.assertEqual((deck, call.call_count), (None, ratelimit.MAX_WAITS + 1))


if __name__ == "__main__":
    unittest.main()
