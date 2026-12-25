"""Connections that survive ordinary network faults (docs/SIMULATION_OPEN_PROBLEMS.md RC8).

An SSL drop from the pooler left a connection ``broken`` but not ``closed``, so every later query on it failed and
the rest of the conversation phase was lost (SIM_20261128_195510); intermittent DNS failures crashed turns. A store
asks ``usable(conn)`` before reusing a connection and opens new ones through ``connect_with_retry``.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable

ATTEMPTS = 3
BACKOFF_S = (0.3, 1.0)


def usable(c: Any) -> bool:
    return c is not None and not getattr(c, "closed", True) and not getattr(c, "broken", False)


def connect_with_retry(connect: Callable[[], Any], attempts: int = ATTEMPTS) -> Any:
    """``connect()`` with bounded retries on psycopg.OperationalError (DNS, refused, SSL); other errors raise."""
    import psycopg
    last: Exception | None = None
    for i in range(max(1, attempts)):
        try:
            return connect()
        except psycopg.OperationalError as e:
            last = e
            if i < attempts - 1:
                time.sleep(BACKOFF_S[min(i, len(BACKOFF_S) - 1)])
    assert last is not None
    raise last


_owned: list[tuple[threading.Thread, Any]] = []
_owned_lock = threading.Lock()


def track(c: Any) -> Any:
    """Note that the calling thread owns ``c``, and close connections whose thread has ended. Server worker threads
    are retired when idle, so their per-thread connections otherwise stay open until Postgres refuses new ones."""
    with _owned_lock:
        dead = [old for t, old in _owned if not t.is_alive()]
        _owned[:] = [(t, old) for t, old in _owned if t.is_alive()]
        _owned.append((threading.current_thread(), c))
    for old in dead:
        try:
            old.close()
        except Exception:  # noqa: BLE001
            pass
    return c
