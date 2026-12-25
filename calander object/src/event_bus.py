"""
In-Memory Event Bus for the Calendar Object.
Publishes lifecycle events (calendar.changed, event.missed) to notify downstream orchestrators.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List

log = logging.getLogger(__name__)


class EventBus:
    def __init__(self):
        self._listeners: Dict[str, List[Callable[[Dict[str, Any]], None]]] = {}

    def subscribe(self, event_name: str, callback: Callable[[Dict[str, Any]], None]) -> None:
        if event_name not in self._listeners:
            self._listeners[event_name] = []
        self._listeners[event_name].append(callback)

    def publish(self, event_name: str, payload: Dict[str, Any]) -> None:
        listeners = self._listeners.get(event_name, [])
        for cb in listeners:
            try:
                cb(payload)
            except Exception as e:
                log.exception("listener for %r failed: %s", event_name, e)

