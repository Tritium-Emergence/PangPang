import tempfile
import unittest
from pathlib import Path

from test_bot_runtime import config
from pangpang.service import Service
from pangpang import usage


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.app = Service(config(self.root), self.root / "data")
        self.work = self.app.store.put("work", {"id": "w", "owner_bot_id": "bot-main", "project_id": "p"})
        self.turn = {"id": "t", "work_id": "w", "bot_id": "bot-main", "trigger_root_request_id": "r"}

    def tearDown(self):
        self.app.store.close()
        self.tmp.cleanup()

    def test_provider_cache_and_reasoning_do_not_double_count(self):
        raw = {"input_tokens": 100, "output_tokens": 50,
               "cache_read_input_tokens": 200, "reasoning_tokens": 20}
        self.assertEqual(usage.normalize(raw, "claude")["total_tokens"], 350)
        codex = {"inputTokens": 300, "cachedInputTokens": 200,
                 "outputTokens": 50, "reasoningOutputTokens": 20, "totalTokens": 350}
        self.assertEqual(usage.normalize(codex, "codex")["total_tokens"], 350)
        self.assertEqual(usage.normalize({"input": True, "output": 12})["coverage"], "unknown")
        self.assertEqual(usage.normalize({"input": 0, "output": 0})["total_tokens"], 0)
        self.assertIsNone(usage.normalize({})["total_tokens"])

    def test_calls_accumulate_and_duplicate_finalization_is_idempotent(self):
        first = usage.begin_call(self.app, self.turn, {"model": "requested"})
        second = usage.begin_call(self.app, self.turn, {"model": "requested"}, purpose="compaction")
        initial = usage.totals(self.app, "project:p")
        self.assertEqual(initial["unknown_events"], 2)
        usage.finish_call(self.app, first, {"input": 100, "output": 10})
        usage.finish_call(self.app, first, {"input": 999, "output": 999})
        usage.finish_call(self.app, second, {"input": 20, "output": 5}, error="length")
        for scope in ("project:p", "work:w", "root:r"):
            total = usage.totals(self.app, scope)
            self.assertEqual(total["known_tokens"], 135)
            self.assertEqual(total["events"], 2)
            self.assertEqual(total["unknown_events"], 0)
            self.assertEqual(total["in_flight"], 0)
        self.assertEqual(self.app.store.get("usage_event", second)["status"], "failed")

    def test_unknown_failed_attempt_is_not_free_and_scope_cannot_move(self):
        call = usage.begin_call(self.app, self.turn, {})
        usage.finish_call(self.app, call, error="connection_lost")
        total = usage.totals(self.app, "work:w")
        self.assertEqual(total["coverage"], "partial")
        self.assertEqual(total["unknown_events"], 1)
        row = self.app.store.get("usage_event", call)
        row.update(scopes=["project:other"], fingerprint="changed")
        with self.assertRaisesRegex(Exception, "usage_scope_conflict"):
            usage.save(self.app, row)

    def test_inclusive_executor_receipt_is_not_charged_twice(self):
        task = {"id": "task", "work_id": "w", "owner_bot_id": "bot-main",
                "root_request_id": "r", "execution_id": "exec-a", "host_id": "h",
                "installation_id": "wrapper-name-is-not-model"}
        receipt = {"status": "failed", "started": 10, "ended": 16,
                   "usage": {"totalTokens": 200}, "usage_coverage": "complete"}
        usage.receipt(self.app, task, receipt)
        usage.receipt(self.app, task, receipt)
        total = usage.totals(self.app, "project:p")
        self.assertEqual((total["events"], total["known_tokens"], total["active_seconds"]), (1, 200, 6))
        self.assertIsNone(self.app.store.get("usage_event", "usage-exec-exec-a")["model"])
        other = dict(task, execution_id="exec-b")
        usage.receipt(self.app, other, {"status": "cancelled"})
        self.assertEqual(usage.totals(self.app, "project:p")["coverage"], "partial")

    def test_task_wall_clock_separates_approval_queue_and_native_duration(self):
        task = {"created": 100, "approved_at": 110, "started": 115, "ended": 145,
                "approval_required": True, "status": "succeeded"}
        self.assertEqual(usage.task_timing(task, 900), {"wall_seconds": 45, "approval_wait_seconds": 10,
            "queue_seconds": 5, "coordinator_active_seconds": 30, "open": False})
        self.assertEqual(usage.task_timing({"created": 100, "approval_required": True,
            "status": "awaiting_approval"}, 120)["queue_seconds"], None)
        self.assertTrue(usage.task_timing(dict(task, status="unknown"), 150)["open"])


if __name__ == "__main__":
    unittest.main()
