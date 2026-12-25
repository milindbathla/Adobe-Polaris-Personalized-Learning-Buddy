"""The chat's engine KB follows admin edits (D98): Engines.kb reloads when the store's fingerprint moves, and only
then, checked at most every orchestrator.kb_refresh_s."""
from __future__ import annotations

from types import SimpleNamespace

from orchestrator.engines import adapters as A


class FakeStore:
    def __init__(self):
        self.fp, self.loads, self.courses = (1,), 0, ["CHE212"]

    def conn(self):
        return None

    def _kb_fingerprint(self, conn):
        return self.fp

    def load_kb(self):
        self.loads += 1
        courses = [SimpleNamespace(code=c) for c in self.courses]
        return SimpleNamespace(structure=SimpleNamespace(courses=courses),
                               competency=SimpleNamespace(skills=[], topics=[], goal_profiles=[]),
                               content=SimpleNamespace(resources=[]), rules=None)


def engines(store) -> A.Engines:
    return A.Engines(registry=None, recommendation=SimpleNamespace(store=store), state=None, clock=None)


def test_the_kb_reloads_only_when_the_fingerprint_moves(monkeypatch):
    monkeypatch.setattr(A, "kb_refresh_s", lambda: 0.0)
    store = FakeStore()
    e = engines(store)
    assert store.loads == 1 and set(e.kb.courses) == {"CHE212"}
    e.kb
    assert store.loads == 1, "an unchanged fingerprint costs one query, no reload"
    store.courses, store.fp = ["CHE212", "CHE499"], (2,)
    assert set(e.kb.courses) == {"CHE212", "CHE499"} and store.loads == 2


def test_the_check_waits_for_the_interval(monkeypatch):
    monkeypatch.setattr(A, "kb_refresh_s", lambda: 3600.0)
    store = FakeStore()
    e = engines(store)
    store.courses, store.fp = ["CHE499"], (2,)
    assert set(e.kb.courses) == {"CHE212"} and store.loads == 1


def test_a_store_without_a_fingerprint_keeps_its_kb(monkeypatch):
    monkeypatch.setattr(A, "kb_refresh_s", lambda: 0.0)

    class JsonStore(FakeStore):
        _kb_fingerprint = None
    store = JsonStore()
    e = engines(store)
    store.courses = ["CHE499"]
    assert set(e.kb.courses) == {"CHE212"} and store.loads == 1
    e.kb = A.KB(store.load_kb())  # tests may still set it
    assert set(e.kb.courses) == {"CHE499"}
