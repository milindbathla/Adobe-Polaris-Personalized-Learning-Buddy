"""Intent scheduler (main 7): a deterministic loop that fires each SCHEDULED_INTENT on its date, event or
condition and hands it back to the kernel as IntentDue (with an idempotency key, so a retry never runs twice).
The kernel re-validates and runs it through the normal pipeline from step 5.

Triggers: DATE {at}; EVENT {event_id | event_kind, lead_days, at (resolved)}; CONDITION {predicate, ...};
RELATIVE {after_entry, days}. Called once a minute by ``run_forever`` and on bus events for EVENT/CONDITION.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta
from typing import Any, Callable, Optional

from orchestrator.contracts.schemas import IntentDue, PersonaEntry
from orchestrator.memory.stores import PersonaStore, StateStore, parse_dt

MAX_ACTIVE = 20  # 7.4.5
log = logging.getLogger(__name__)


class IntentScheduler:
    def __init__(self, persona: PersonaStore, state: StateStore, clock: Callable,
                 deliver: Callable[[IntentDue], Any], students: Callable[[], list[str]],
                 condition: Callable[[str, dict[str, Any]], bool]):
        self.persona, self.state, self.clock, self.deliver = persona, state, clock, deliver
        self.students, self.condition = students, condition
        self._stop = threading.Event()
        # other periodic jobs that ride on this loop (the onboarding handoff retry sweep, D39)
        self.periodic: list[Callable[[], Any]] = []

    def due(self, sid: str) -> list[tuple[PersonaEntry, str]]:
        now = self.clock()
        out = []
        for e in self.persona.live(sid, ["SCHEDULED_INTENT"]):
            if e.status != "ACTIVE" or not e.trigger or e.fire_count > 0:
                continue
            t = e.trigger
            typ = t.get("type")
            fire = False
            if typ in ("DATE", "EVENT") and t.get("at"):
                fire = parse_dt(t["at"]) <= now
            elif typ == "CONDITION":
                fire = self.condition(sid, t)
            elif typ == "RELATIVE":
                base = self.persona.get(sid, t.get("after_entry", ""))
                if base and base.status == "FULFILLED" and base.invalid_at:
                    fire = parse_dt(base.invalid_at) + timedelta(days=int(t.get("days", 0))) <= now
            if fire:
                out.append((e, typ))
        return out

    def tick(self, only: Optional[str] = None) -> list[dict[str, Any]]:
        fired = []
        for sid in ([only] if only else self.students()):
            try:
                seen = set(self.state.load(sid)["processed_keys"])
                due = self.due(sid)
            except Exception:  # noqa: BLE001  one student's bad state must not stop everyone else's reminders
                log.exception("scheduler: cannot read due intents for %s", sid)
                continue
            for e, typ in due:
                key = f"{e.entry_id}#{e.fire_count + 1}"
                if key in seen:
                    continue
                ev = IntentDue(student_id=sid, session_id="scheduler", entry_id=e.entry_id, idempotency_key=key,
                               trigger_type=typ)  # type: ignore[arg-type]
                try:
                    fired.append({"entry_id": e.entry_id, "key": key, "result": self.deliver(ev)})
                except Exception:  # noqa: BLE001
                    log.exception("scheduler: firing %s for %s failed", key, sid)
                    fired.append({"entry_id": e.entry_id, "key": key, "result": {"status": "ERROR"}})
        return fired

    def run_forever(self, every_s: float = 60.0) -> threading.Thread:
        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.tick()
                except Exception:  # noqa: BLE001  never let one bad entry stop the loop
                    log.exception("scheduler tick failed")
                self.run_periodic()
                self._stop.wait(every_s)

        th = threading.Thread(target=loop, name="intent-scheduler", daemon=True)
        th.start()
        return th

    def run_periodic(self) -> list[Any]:
        out = []
        for job in list(self.periodic):
            try:
                out.append(job())
            except Exception:  # noqa: BLE001  a failing job must not stop reminders
                log.exception("scheduler: periodic job %s failed", getattr(job, "__name__", job))
        return out

    def stop(self) -> None:
        self._stop.set()


def count_active(persona: PersonaStore, sid: str) -> int:
    return len([e for e in persona.live(sid, ["SCHEDULED_INTENT"]) if e.status in ("ACTIVE", "PROPOSED")])


_ = time
