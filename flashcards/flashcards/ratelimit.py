"""Wait out rate limits and busy servers instead of losing pages."""

from __future__ import annotations

import re
import threading
import time
from typing import Callable

MAX_WAITS = 15          # per request
MAX_DELAY = 90.0        # seconds
BUSY_DELAYS = (5, 10, 20, 40, 60)  # "model is experiencing high demand" (HTTP 503)
# No amount of waiting inside one run fixes these.
HOPELESS = re.compile(r"per\s?day|daily|insufficient[_ ]quota|credit balance", re.I)
RETRY_HINT = re.compile(r"(?:retry in|try again in|retryDelay\"?:\s*\")\s*(?:(\d+)m(?!s))?\s*([\d.]+)\s*(ms|s)", re.I)

# One pause per model, shared by all threads, so parallel requests do not keep hitting the limit.
_resume_at: dict[str, float] = {}
_lock = threading.Lock()


def retry_delay(message: str, attempt: int) -> float:
    """The wait the provider asks for, or a growing default."""
    match = RETRY_HINT.search(message)
    if match:
        minutes, value, unit = match.groups()
        seconds = float(value) / (1000 if unit.lower() == "ms" else 1) + 60 * int(minutes or 0)
        return min(seconds + 1.0, MAX_DELAY)
    return min(15.0 * (attempt + 1), MAX_DELAY)


def call_with_rate_limit(request: Callable, model: str, notify: Callable[[str], None] | None = None):
    """Run request(), sleeping and retrying while the provider says we are going too fast."""
    import litellm

    waits = busy = 0
    while True:
        while True:
            with _lock:
                pause = _resume_at.get(model, 0.0) - time.monotonic()
            if pause <= 0:
                break
            time.sleep(min(pause, MAX_DELAY))
        try:
            return request()
        except litellm.RateLimitError as e:
            message = str(e)
            if waits == MAX_WAITS or HOPELESS.search(message):
                raise
            delay = retry_delay(message, waits)
            waits += 1
            with _lock:
                first = _resume_at.get(model, 0.0) <= time.monotonic()
                _resume_at[model] = max(_resume_at.get(model, 0.0), time.monotonic() + delay)
            if first and notify:
                notify(f"Rate limit reached; waiting {delay:.0f}s before continuing...")
        except litellm.ServiceUnavailableError:
            if busy == len(BUSY_DELAYS):
                raise
            delay = BUSY_DELAYS[busy]
            busy += 1
            if notify:
                notify(f"The model is busy; trying again in {delay}s...")
            time.sleep(delay)
