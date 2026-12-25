"""Tests for the buddy-side hook, with stand-ins for the services.

    backend/.venv/bin/python -I -m unittest discover -s db-viewer/buddy-link -p 'test_*.py'
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import viewer_hook as hook  # noqa: E402


class Orch:
    def __init__(self):
        self._cache = {"S1": "old", "S2": "old", "S3": "old"}
        self.engine = "old engine"


class Service:
    def __init__(self, results=None):
        self.orch = Orch()
        self.replans = []
        self.results = results or {}

    def replan(self, student, event, now=None, dry_run=False, include_plan=True):
        self.replans.append((student, event))
        outcome = self.results.get(student, {"committed": True, "plan_version": 7})
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class Chat:
    def __init__(self):
        self.published = []
        self.refreshed = 0

        class Bus:
            def publish(inner, event):
                self.published.append(event)
        self.bus = Bus()


def change(kind="profile.changed", student="S1", affected=None, replanned=None, **extra):
    return {"event_id": "evt_1", "event_type": kind, "student_id": student, "source": "db-viewer",
            "payload": {"affected_students": affected if affected is not None else ([student] if student else []), "replanned": replanned, **extra}}


class ApplyChange(unittest.TestCase):
    def setUp(self):
        self.svc, self.reloads = Service(), []
        self.rebuild = lambda svc, chat: (self.reloads.append(1), setattr(svc.orch, "engine", "new engine"), svc.orch._cache.clear())

    def run_it(self, c, chat=None, relay=None, replan=True):
        return hook.apply_change(c, svc=self.svc, rebuild=self.rebuild, chat=chat, relay=relay, replan=replan,
                                 event=lambda student, kind, event_id: (kind, student, "db-viewer"))

    def test_a_student_change_forgets_only_that_students_old_plan_and_plans_again(self):
        reply = self.run_it(change("goal.changed", "S2"))
        self.assertEqual(sorted(self.svc.orch._cache), ["S1", "S3"])
        self.assertEqual(self.svc.replans, [("S2", "goal.changed")])
        self.assertEqual((reply["status"], reply["students"][0]["plan_version"]), ("done", 7))
        self.assertEqual(self.reloads, [])

    def test_nothing_is_planned_twice_when_the_app_already_planned(self):
        reply = self.run_it(change(replanned={"status": "done", "plan_version": 9, "detail": ""}))
        self.assertEqual(self.svc.replans, [])
        self.assertEqual((reply["status"], reply["students"][0]["plan_version"]), ("done", 9))
        self.assertEqual(sorted(self.svc.orch._cache), ["S2", "S3"], "the old memory is still dropped")

    def test_an_earlier_rejection_is_passed_on(self):
        reply = self.run_it(change(replanned={"status": "plan_rejected", "detail": "21 credits, below the minimum"}))
        self.assertEqual((reply["status"], reply["detail"]), ("plan_rejected", "21 credits, below the minimum"))

    def test_a_rejected_new_plan_is_reported_with_its_reason(self):
        self.svc.results["S1"] = {"committed": False, "validation": [{"message": "too few credits"}, {"message": "x"}]}
        reply = self.run_it(change())
        self.assertEqual((reply["status"], reply["detail"]), ("plan_rejected", "too few credits (and 1 more)"))

    def test_a_course_change_reloads_the_catalogue_once_then_plans_each_affected_student(self):
        reply = self.run_it(change("kb.rebuilt", None, affected=["S1", "S3"]))
        self.assertEqual(self.reloads, [1])
        self.assertEqual(self.svc.replans, [("S1", "profile.changed"), ("S3", "profile.changed")])
        self.assertEqual((reply["status"], len(reply["students"])), ("done", 2))
        self.assertIn("catalogue", reply["detail"])

    def test_a_catalogue_that_will_not_load_keeps_the_old_one_and_fails_clearly(self):
        def broken(svc, chat):
            raise ValueError("KB integrity problems: course X")
        reply = hook.apply_change(change("kb.rebuilt", None, affected=["S1"]), svc=self.svc, rebuild=broken, replan=True)
        self.assertEqual(reply["status"], "failed")
        self.assertIn("KB integrity", reply["detail"])
        self.assertEqual(self.svc.replans, [])
        self.assertEqual(self.svc.orch.engine, "old engine")

    def test_the_chat_service_is_told_in_its_own_terms_and_without_planning(self):
        chat = Chat()
        reply = self.run_it(change("evidence.recorded", "S2"), chat=chat, replan=False)
        self.assertEqual(chat.published, [("evidence.recorded", "S2", "db-viewer")])
        self.assertEqual(self.svc.replans, [])
        self.assertEqual(reply["status"], "done")
        chat = Chat()
        self.run_it(change("kb.rebuilt", None, affected=["S1"]), chat=chat, replan=False)
        self.assertEqual(chat.published, [], "a catalogue change has no student event")

    def test_a_planning_failure_is_pending_when_the_planner_is_unreachable_else_failed(self):
        self.svc.results["S1"] = RuntimeError("boom")
        self.assertEqual(self.run_it(change())["status"], "failed")

    def test_the_relay_to_the_chat_service_adds_its_result(self):
        seen = []
        reply = self.run_it(change(), relay=lambda c: seen.append(c) or {"status": "done", "detail": "chat service refreshed"})
        self.assertEqual(seen[0]["event_id"], "evt_1")
        self.assertIn("chat service refreshed", reply["detail"])
        down = self.run_it(change(), relay=lambda c: (_ for _ in ()).throw(OSError("connection refused")))
        self.assertEqual(down["status"], "pending")
        self.assertIn("chat service", down["detail"])

    def test_the_worst_result_wins(self):
        self.svc.results = {"S1": {"committed": True}, "S2": {"committed": False, "validation": [{"message": "no"}]}}
        self.assertEqual(self.run_it(change("kb.rebuilt", None, affected=["S1", "S2"]))["status"], "plan_rejected")


if __name__ == "__main__":
    unittest.main()
