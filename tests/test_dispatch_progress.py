"""Progress and isolation across queue and context page boundaries."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from pangpang.runtime import Runtime
from pangpang.service import Service
from test_bot_runtime import config


class DispatchProgressTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.app = Service(config(Path(root.name)), Path(root.name) / "data")
        self.store = self.app.store
        self.addCleanup(self.store.close)
        self.addCleanup(self.app.vault.close)
        self.rt = Runtime(self.app)
        self.sched = self.rt.scheduler
        self.editor = self.app.create_bot({"name": "Editor", "role": "edit"})["id"]

    def send(self, key, bot="bot-main"):
        return self.app.send(bot, {"text": key}, key)

    def test_queue_wake_once_after_outer_commit_never_on_rollback_or_history(self):
        with patch.object(self.sched, "notify", wraps=self.sched.notify) as notify:
            with self.assertRaises(RuntimeError), self.store.atomic():
                self.send("discard")
                raise RuntimeError()
            notify.assert_not_called()
            with self.store.atomic():
                self.send("first")
                self.send("second")
                notify.assert_not_called()
            notify.assert_called_once()
            self.assertTrue(self.sched._wake.is_set())
            claimed = self.sched.claim_one()
            self.store.put("turn", dict(claimed, history=["progress"]))
            notify.assert_called_once()
            self.store.put("turn", dict(claimed, status="queued", not_before=time.time() + 20))
            self.assertEqual(notify.call_count, 2)

    def test_notify_between_empty_claim_and_wait_survives(self):
        def race():
            self.send("arrived")
            self.sched.notify()
        def check_wait(**kwargs):
            self.sched._stop.set()
            self.assertTrue(self.sched._wake.is_set())
        with patch.object(self.sched, "claim_one", side_effect=race), \
             patch.object(self.sched._wake, "wait", side_effect=check_wait):
            self.sched.run_forever()
        self.sched.stop()
        self.assertIsNotNone(self.sched.claim_one())

    def test_empty_and_deferred_queues_skip_running_snapshot(self):
        self.send("in flight")
        self.assertIsNotNone(self.sched.claim_one())
        with patch.object(self.sched, "_running_turns", wraps=self.sched._running_turns) as snapshot:
            self.assertIsNone(self.sched.claim_one())
            later = self.send("later", self.editor)
            turn = self.store.get("turn", later["turn_id"])
            self.store.put("turn", dict(turn, not_before=time.time() + 60))
            self.assertIsNone(self.sched.claim_one())
            snapshot.assert_not_called()
            self.store.put("turn", dict(turn, not_before=0))
            self.assertEqual(self.sched.claim_one()["id"], turn["id"])
            # Admission is still checked again under the transaction lock.
            self.assertEqual(snapshot.call_count, 2)

    def test_oldest_p0_beyond_first_page_survives_saturated_bot(self):
        for i in range(2):
            self.send(f"running{i}")
            self.assertIsNotNone(self.sched.claim_one())
        other = self.send("other", self.editor)
        with self.store.atomic():
            for i in range(1000):
                self.send(f"backlog{i}")
        self.assertEqual(self.sched.claim_one()["id"], other["turn_id"])
        sql = []
        self.store.db.set_trace_callback(sql.append)
        try:
            self.assertIsNone(self.sched.claim_one())
        finally:
            self.store.db.set_trace_callback(None)
        self.assertFalse(any(q.startswith("BEGIN") for q in sql))
        self.assertLess(len(sql), 30)

    def test_newer_p0_beats_older_background_across_pages(self):
        old = self.send("background")
        turn = self.store.get("turn", old["turn_id"])
        self.store.put("turn", dict(turn, priority=3))
        deadline = time.time() + 100
        with self.store.atomic():
            for i in range(1000):
                delay = deadline if i == 999 else deadline + 100
                self.store.put("turn", dict(turn, id=f"delayed{i}", not_before=delay))
        top = self.send("user", self.editor)
        self.assertEqual(self.sched.claim_one()["id"], top["turn_id"])
        self.assertEqual(self.sched._next_deadline(time.time()), deadline)

    def test_live_dependencies_and_latest_results_survive_long_history(self):
        m = self.send("goal")
        wid = m["work_id"]
        turn = self.store.get("turn", m["turn_id"])
        def delegate():
            return self.app.delegate("bot-main", wid, {"target_bot_id": self.editor,
                "goal": "edit", "request": "edit", "acceptance": ["file"]})
        early = delegate()
        with self.store.atomic():
            for i in range(500):
                self.store.put("dependency", {"id": f"d{i}", "source_work_id": wid,
                    "kind": "child_work", "target_id": f"past{i}", "status": "settled"})
        late = delegate()
        foreign = self.send("foreign", self.editor)
        self.store.put("dependency", {"id": "foreign", "source_work_id": foreign["work_id"],
            "kind": "child_work", "target_id": "unrelated", "status": "pending"})
        work = self.store.get("work", wid)
        work["pending_dep_ids"].extend(["foreign", "missing"])
        self.store.put("work", work)
        system = self.rt.context(turn)[0]["content"]
        packet = json.loads(system[system.index("{"):])
        detail = self.rt.invoke(turn, "read_work", {"work_id": wid})
        for payload, limit in [(packet, 200), (detail, 20)]:
            ids = [dep["id"] for dep in payload["dependencies"]]
            self.assertTrue({early["dependency_id"], late["dependency_id"], "d499"} <= set(ids))
            self.assertNotIn("foreign", ids)
            self.assertEqual(len(ids), len(set(ids)))
            self.assertLessEqual(len(ids), limit)

        # Even after settlement, an older dependency is still part of the
        # current evidence when the turn consumes its execution result.
        self.app.settle_dependency(early["dependency_id"], "success", summary="ready")
        result = next(m for m in self.store.find("message", work_id=wid)
                      if m.get("dependency_id") == early["dependency_id"])
        system = self.rt.context(dict(turn, message_ids=[result["id"]]))[0]["content"]
        deps = json.loads(system[system.index("{"):])["dependencies"]
        self.assertIn(early["dependency_id"], {d["id"] for d in deps})
        self.assertNotIn("foreign", {d["id"] for d in deps})

    def test_delivery_budget_is_live_and_cannot_grant_capacity(self):
        m = self.send("budget")
        turn = self.store.get("turn", m["turn_id"])
        self.app.scheduler_config.update(max_outstanding_dependencies_per_work=1,
                                         max_model_turns_per_root=2)
        def options():
            system = self.rt.context(turn)[0]["content"]
            return json.loads(system[system.index("{"):])["execution_options"]
        self.assertEqual(options()["free_dependencies"], 1)
        self.assertEqual(options()["remaining_root_turns"], 1)
        body = {"target_bot_id": self.editor, "goal": "edit",
                "request": "edit", "acceptance": ["file"]}
        self.app.delegate("bot-main", m["work_id"], body)
        self.assertEqual(options()["free_dependencies"], 0)
        from pangpang.store import Fault
        with self.assertRaisesRegex(Fault, "outstanding_dependencies"):
            self.app.delegate("bot-main", m["work_id"], body)

    def test_child_settlement_uses_the_owning_parent_and_recovers_missing_pointer(self):
        m = self.send("parent")
        h = self.app.delegate("bot-main", m["work_id"], {"target_bot_id": self.editor,
            "goal": "g", "request": "r", "acceptance": ["a"]})
        dep = self.store.get("dependency", h["dependency_id"])
        child = self.store.get("work", h["work_id"])
        self.store.put("dependency", dict(dep, id="other", source_work_id="unrelated"))
        parent = self.store.get("work", m["work_id"])
        self.store.put("work", dict(parent, pending_dep_ids=["other", "absent", dep["id"]]))
        with patch.object(self.app, "_all", side_effect=AssertionError("unexpected scan")):
            self.assertEqual(self.app._parent_dependency(child), dep)
        parent["pending_dep_ids"] = []
        self.store.put("work", parent)
        self.app.cancel_work(child["id"])
        self.assertEqual(self.store.get("dependency", dep["id"])["outcome"], "cancelled")
        self.assertEqual(self.store.get("dependency", "other")["status"], "pending")

    def test_cancel_reaches_queued_turn_after_terminal_history(self):
        goal = self.send("cancel")
        turn = self.store.get("turn", goal["turn_id"])
        with self.store.atomic():
            for i in range(1001):
                self.store.put("turn", dict(turn, id=f"past{i}", status="done"))
            self.store.put("turn", dict(turn, id="tail"))
        self.app.cancel_work(goal["work_id"])
        self.assertEqual(self.store.get("turn", "tail")["status"], "cancelled")

    def test_eight_delegations_join_once_and_nine_fail_before_dispatch(self):
        from pangpang.planner_prompt import MAX_TOOL_BATCH
        from test_bot_runtime import call

        def batch(size):
            calls = []
            for i in range(size):
                item = call("delegate", target_bot_id=self.editor,
                            goal=f"edit {i}", request=f"item {i}", acceptance=["text"])
                calls.append(dict(item["tool_calls"][0], id=f"job{i}"))
            return {"role": "assistant", "tool_calls": calls}, {}

        class Planner:
            def complete(self, profile, messages, tools):
                if len(messages) == 0:
                    raise AssertionError("empty context")
                if "too many" in messages[-1]["content"]:
                    return batch(MAX_TOOL_BATCH + 1)
                if "split work" in messages[-1]["content"]:
                    return batch(MAX_TOOL_BATCH)
                return {"content": "done"}, {}

        self.assertEqual(MAX_TOOL_BATCH, 8)
        runtime = Runtime(self.app, Planner())
        invalid = self.send("too many")
        runtime.scheduler.run_one_sync()
        self.assertEqual(self.store.get("turn", invalid["turn_id"])["error"], "invalid_tool_batch")
        self.assertEqual(self.store.count("dependency"), 0)
        goal = self.send("split work")
        wid = goal["work_id"]
        runtime.scheduler.run_one_sync()
        self.assertEqual(self.store.count("dependency", status="pending"), MAX_TOOL_BATCH)
        for left in reversed(range(MAX_TOOL_BATCH)):
            runtime.scheduler.run_one_sync()
            self.assertEqual(self.store.count("dependency", status="pending"), left)
            self.assertEqual(self.store.count("turn", work_id=wid, status="queued"), int(left == 0))
        runtime.scheduler.run_one_sync()
        self.assertEqual(self.store.get("work", wid)["status"], "delivered")
        self.assertEqual(self.store.count("turn", work_id=wid), 2)
