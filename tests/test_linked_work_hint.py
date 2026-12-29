"""A tab can still point at the provisional Work after link_work commits."""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from test_bot_runtime import config
from pangpang.service import Service
from pangpang.store import Fault


class LinkedWorkHintTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.app = Service(config(root), root / "data")
        self.app.semantic_gate = None
        self.store = self.app.store
        self.addCleanup(self.store.close)
        self.a = self.app.send("bot-main", {"text": "季度报表"}, "report")["work_id"]
        self.entry = self.app.send("bot-main", {"text": "核对毛利率"}, "margin")
        self.b = self.entry["work_id"]
        self.body = {"text": "去年呢", "work_hint_id": self.b}

    def _link(self):
        self.app.link_work(self.entry["turn_id"], self.a)
        self.assertEqual(self.store.get("message", self.entry["message_id"])["work_id"], self.a)

    def _route(self, choice, **extra):
        verdict = dict(choice=choice, confidence=0.95, **extra)
        with patch.object(self.app, "_local_continuation_verdict", return_value=verdict) as model:
            route = self.app.resolve_continuation("bot-main", self.body)
            model.assert_called_once()
        return route

    def test_current_and_unsure_use_the_rebound_conversation(self):
        self._link()
        for choice, quality in (("CONTINUE_CURRENT", "confident"), ("UNSURE", "default_continue")):
            with self.subTest(choice=choice):
                route = self._route(choice)
                sent = self.app.send("bot-main", self.body, choice, routing=route)
                self.assertEqual(sent["work_id"], self.a)
                self.assertEqual(sent["route_quality"], quality)
                self.assertEqual(route["work_hint_id"], self.a)
                self.assertEqual([w["work_id"] for w in route["candidate_snapshot"]], [self.a, None])
                self.assertEqual(route["candidate_snapshot"][0]["capsule"]["goal"], "季度报表")
                self.assertEqual(self.store.get("message", sent["message_id"])["work_hint_id"], self.a)
        self.assertEqual(len(self.store.find("work")), 2)

    def test_link_between_classification_and_commit_preserves_authority(self):
        target = self.store.get("work", self.a)
        target.update(grant_write=False, required_host_id="local", constraints=["只读"])
        self.store.put("work", target)

        def classify(content, hint, recent):
            self.assertEqual(hint["id"], self.b)
            pool.submit(self._link).result(timeout=5)
            return {"choice": "CONTINUE_CURRENT", "confidence": 0.99}

        with ThreadPoolExecutor(max_workers=1) as pool:
            with patch.object(self.app, "_local_continuation_verdict", side_effect=classify):
                route = self.app.resolve_continuation("bot-main", self.body)
        self.assertEqual(route["work_id"], self.b)
        sent = self.app.send("bot-main", self.body, "racing", routing=route)
        self.assertEqual(sent["work_id"], self.a)
        event = self.store.get("routing_event", sent["routing_event_id"])
        self.assertEqual(event["candidate_snapshot"][0]["work_id"], self.b)
        self.assertEqual(event["resolved_work_id"], self.a)
        msg = self.store.get("message", sent["message_id"])
        auth = self.store.get("root_request", msg["root_request_id"])["authorization"]
        self.assertEqual(auth, {"grant_write": False, "required_host_id": "local"})
        self.assertEqual(self.store.get("work", self.a)["constraints"], ["只读"])
        self.assertEqual(len(self.store.find("work")), 2)

    def test_link_of_other_candidate_during_classification(self):
        other = self.app.send("bot-main", {"text": "其他"}, "other")["work_id"]
        self.body["work_hint_id"] = other
        route = self._route("CONTINUE_OTHER", candidate_work_id=self.b)
        self._link()
        sent = self.app.send("bot-main", self.body, "racing-other", routing=route)
        self.assertEqual(sent["work_id"], self.a)
        self.assertTrue(sent["work_switched"])

    def test_invalid_link_at_commit_rolls_back_instead_of_forking(self):
        route = self._route("UNSURE")
        self._link()
        self.store.put("work", dict(self.store.get("work", self.a), room=True))
        with self.assertRaises(Fault) as error:
            self.app.send("bot-main", self.body, "invalid", routing=route)
        self.assertEqual(error.exception.code, "state_conflict")
        self.assertEqual(len(self.store.find("work")), 2)
        self.assertEqual(len(self.store.find("message")), 2)

    def test_rebound_target_cancelled_after_classification(self):
        self._link()
        route = self._route("CONTINUE_CURRENT")
        self.store.put("work", dict(self.store.get("work", self.a), status="cancelled"))
        with self.assertRaises(Fault) as error:
            self.app.send("bot-main", self.body, "cancelled", routing=route)
        self.assertEqual(error.exception.code, "state_conflict")
        self.assertEqual(len(self.store.find("work")), 2)

    def test_validate_each_link_and_bound_broken_chains(self):
        original = self.store.get("work", self.b)
        self.store.put("work", dict(original, related_work_id=self.a))
        self.assertEqual(self.app._validated_work_hint("bot-main", self.body)["id"], self.b)
        self._link()
        middle = dict(self.store.get("work", self.b), id="middle")
        self.store.put("work", middle)
        self.store.put("work", dict(original, status="linked", related_work_id="middle"))
        self.assertEqual(self.app._validated_work_hint("bot-main", self.body)["id"], self.a)
        for invalid in ({"owner_bot_id": "other"}, {"room": True}, {"kind": "routine"},
                        {"parent_work_id": self.a}, {"related_work_id": self.b},
                        {"related_work_id": None}, {"related_work_id": [self.a]},
                        {"related_work_id": "missing"}, {"cancel_requested": True},
                        {"status": "failed"}, {"status": "cancelled"}):
            with self.subTest(invalid=invalid):
                self.store.put("work", dict(middle, **invalid))
                self.assertIsNone(self.app._validated_work_hint("bot-main", self.body))
        for index in range(7):
            self.store.put("work", dict(middle, id="middle" if not index else str(index),
                                        related_work_id=str(index + 1) if index < 6 else self.a))
        self.assertIsNone(self.app._validated_work_hint("bot-main", self.body))

    def test_new_topic_and_explicit_targets_still_win(self):
        self._link()
        self.assertIsNone(self._route("NEW_TOPIC")["work_id"])
        with patch.object(self.app, "_local_continuation_verdict", return_value=None):
            self.assertIsNone(self.app.resolve_continuation("bot-main", self.body)["work_id"])
        fresh = self.app.send("bot-main", dict(self.body, new_work=True), "fresh")
        self.assertNotIn("continued_from", self.store.get("work", fresh["work_id"]))
        for field in ("continue_work_id", "work_id"):
            body = dict(self.body, **{field: self.b})
            route = self.app.resolve_continuation("bot-main", body) if field == "continue_work_id" else None
            sent = self.app.send("bot-main", body, field, routing=route)
            fork = self.store.get("work", sent["work_id"])
            self.assertEqual(fork["continued_from"], self.b)

    def test_explicit_correction_still_forks_the_named_work(self):
        self._link()
        previous = self.app.send("bot-main", {"text": "附表", "stream_id": "tab"}, "previous")
        self.app.finish_turn(self.store.get("turn", previous["turn_id"]), "已附上")
        body = dict(self.body, correct_to_work_id=self.b, stream_id="tab",
                    last_seen_event_id=self.store.get("state", "bot-main")["last_delivery_ref"])
        route = self.app.resolve_continuation("bot-main", body)
        self.assertEqual(route["route_source"], "user_correction")
        sent = self.app.send("bot-main", body, "correction", routing=route)
        self.assertEqual(self.store.get("work", sent["work_id"])["continued_from"], self.b)
        self.assertIsNotNone(sent["routing_correction_id"])


if __name__ == "__main__":
    unittest.main()
