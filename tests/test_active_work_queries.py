"""The scheduler must see current state even after years of closed turns."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from pangpang.service import Service
from pangpang.store import Fault, Store
from test_bot_runtime import config


class ActiveWorkQueries(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.app = Service(config(root), root / "data")
        self.st = self.app.store
        self.addCleanup(self.st.close)

    def _legacy_indexes(self):
        with self.st.atomic():
            self.st.db.execute("DROP INDEX work_pending")
            for field in ("deadline", "queue_deadline"):
                self.st.db.execute(f"DROP INDEX objects_{field}")
                self.st.db.execute(f"CREATE INDEX objects_{field} ON objects(kind,json_extract(data,'$.{field}'))")

    def test_failed_upgrade_keeps_both_old_indexes(self):
        self._legacy_indexes()

        def reject_last_create(action, name, *args):
            if action == sqlite3.SQLITE_CREATE_INDEX and name == "work_pending":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        self.st.db.set_authorizer(reject_last_create)
        try:
            with self.assertRaises(sqlite3.DatabaseError):
                self.st._ensure_scheduler_indexes()
        finally:
            self.st.db.set_authorizer(None)
        indexes = {r["name"]: r["partial"] for r in self.st.db.execute("PRAGMA index_list(objects)")}
        self.assertEqual(indexes["objects_deadline"], 0)
        self.assertEqual(indexes["objects_queue_deadline"], 0)
        self.assertNotIn("work_pending", indexes)
        self.st._ensure_scheduler_indexes()
        self.assertIsNone(self.st.queued_turn_id("w"))

    def test_deadline_upgrade_preserves_due_future_and_missing_values(self):
        self._legacy_indexes()
        path = self.st.db.execute("PRAGMA database_list").fetchone()[2]
        fields = (("dependency", "pending", "deadline"), ("task", "queued", "queue_deadline"))
        for kind, status, field in fields:
            for name, extra in (("absent", {}), ("null", {field: None}), ("due", {field: 2}),
                                ("future", {field: 3}), ("other", {field: 1, "status": "done"})):
                self.st.put(kind, {"id": name, "status": status, **extra})
        upgraded = Store(path)
        self.addCleanup(upgraded.close)
        for kind, status, field in fields:
            traces = []
            upgraded.db.set_trace_callback(traces.append)
            try:
                due = upgraded.find_due(kind, status, field, 2)
                self.assertEqual([r["id"] for r in due], ["due"])
                self.assertEqual(upgraded.soonest_future(kind, status, field, 2), 3)
            finally:
                upgraded.db.set_trace_callback(None)
            for query in traces:
                plan = [r[3] for r in upgraded.db.execute("EXPLAIN QUERY PLAN " + query)]
                self.assertTrue(any("objects_" + field in row for row in plan), plan)
            self.assertEqual({r["id"] for r in upgraded.find(kind, **{field: None})}, {"absent", "null"})
            upgraded.put(kind, {**due[0], field: None})
            self.assertEqual(upgraded.find_due(kind, status, field, 2), [])
        version = upgraded.db.execute("PRAGMA schema_version").fetchone()[0]
        reopened = Store(path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.db.execute("PRAGMA schema_version").fetchone()[0], version)
        partial = {r["name"] for r in reopened.db.execute("PRAGMA index_list(objects)") if r["partial"]}
        self.assertTrue({"objects_deadline", "objects_queue_deadline", "work_pending"} <= partial)
        # A repeat check must remain read-only even with a writer on another connection.
        reopened.db.execute("PRAGMA busy_timeout=0")
        with upgraded.atomic():
            reopened._ensure_scheduler_indexes()
        self.assertEqual(reopened.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_inbox_matches_old_filter_and_causal_order_across_tied_pages(self):
        with self.st.atomic():
            for i in range(1003):
                self.st.put("message", {"id": str(1003-i), "work_id": "w", "sequence": i % 3,
                                        "created": 1, "inbox_eligible": True})
            for i, changes in enumerate([
                {"consumed_by_turn_id": None}, {"consumed_by_turn_id": "already"},
                {"consumed_by_turn_id": ""}, {"inbox_eligible": False},
                {"inbox_eligible": "1"}, {"inbox_eligible": 2}, {"inbox_eligible": 1},
                {"permission_hold": True}, {"work_id": "other"},
            ]):
                self.st.put("message", dict({"id": f"m{i}", "work_id": "w", "inbox_eligible": True}, **changes))
            self.st.put("message", {"id": "old", "work_id": "w"})
            self.st.db.execute("UPDATE objects SET created=1 WHERE kind='message'")
        old = self.app._all("message", work_id="w", inbox_eligible=True, consumed_by_turn_id=None)
        self.assertEqual(len(old), 1006)
        self.assertEqual(self.st.work_inbox("w"), old)
        old.sort(key=lambda m: (m.get("sequence", 0), m.get("created", 0)))
        self.assertEqual(self.app._work_inbox("w"), old)
        self.assertEqual(len(self.app._scheduling_inbox(old)), 1005)

    def test_busy_target_and_running_lookup_past_first_thousand_turns(self):
        target = self.app.send("bot-main", {"text": "first"}, "target")
        wid = target["work_id"]
        with self.st.atomic():
            initial = self.st.get("turn", target["turn_id"])
            self.st.put("turn", dict(initial, status="done"))
            for i in range(1000):
                self.st.put("turn", {"id": f"closed{i}", "work_id": wid, "status": "done"})
            running = self.st.put("turn", dict(initial, id="active", status="running"))
        self.assertEqual(self.app._running_turn(wid), running)
        self.assertIsNone(self.app._running_turn("other"))
        entry = self.app.send("bot-main", {"text": "follow-up"}, "entry")
        with self.assertRaises(Fault) as caught:
            self.app.link_work(entry["turn_id"], wid)
        self.assertEqual(caught.exception.code, "target_busy")
        self.assertEqual(self.st.get("turn", entry["turn_id"])["work_id"], entry["work_id"])
        self.assertEqual(self.st.get("turn", "active"), running)

    def test_pending_membership_tracks_moves_claims_consumption_and_rollback(self):
        first = self.st.put("turn", {"id": "z", "status": "queued", "work_id": "w"})
        msg = self.st.put("message", {"id": "m", "work_id": "w", "inbox_eligible": True})
        self.assertFalse(self.st.has_live_turn("w", exclude_id="z"))
        with self.assertRaises(RuntimeError), self.st.atomic():
            second = self.st.put("turn", dict(first, id="a"))
            self.st.db.execute("UPDATE objects SET created=1 WHERE kind='turn'")
            self.assertEqual(self.st.queued_turn_id("w"), "z")
            self.assertTrue(self.st.has_live_turn("w", exclude_id="z"))
            self.st.put("turn", dict(first, status="running"))
            self.assertEqual(self.st.queued_turn_id("w"), "a")
            self.st.put("turn", dict(second, status="cancelled"))
            self.assertIsNone(self.st.queued_turn_id("w"))
            self.assertTrue(self.st.has_live_turn("w"))
            self.assertFalse(self.st.has_live_turn("w", exclude_id="z"))
            self.st.put("message", dict(msg, consumed_by_turn_id="z"))
            self.assertEqual(self.st.work_inbox("w"), [])
            self.st.put("message", dict(msg, work_id="other"))
            self.assertEqual(self.st.work_inbox("w"), [])
            self.assertEqual(self.st.work_inbox("other")[0]["id"], "m")
            raise RuntimeError("rollback")
        self.assertEqual(self.st.work_inbox("w"), [msg])
        self.assertEqual(self.st.work_inbox("other"), [])
        self.assertEqual(self.st.queued_turn_id("w"), "z")
        self.assertIsNone(self.st.running_turn_id("w"))

    def test_existing_state_is_indexed_and_queries_seek_without_sorting(self):
        path = self.st.db.execute("PRAGMA database_list").fetchone()[2]
        self.st.put("turn", {"id": "q", "work_id": "w", "status": "queued"})
        msg = self.st.put("message", {"id": "m", "work_id": "w", "inbox_eligible": True})
        self.st.db.execute("DROP INDEX work_pending")
        reopened = Store(path)
        self.addCleanup(reopened.close)
        queries = []
        reopened.db.set_trace_callback(queries.append)
        try:
            self.assertEqual(reopened.queued_turn_id("w"), "q")
            self.assertEqual(reopened.work_inbox("w"), [msg])
        finally:
            reopened.db.set_trace_callback(None)
        self.assertEqual(len(queries), 2)
        for query in queries:
            plan = [r[3] for r in reopened.db.execute("EXPLAIN QUERY PLAN " + query)]
            self.assertTrue(any("SEARCH" in row and "work_pending" in row for row in plan), plan)
            self.assertFalse(any("TEMP B-TREE" in row for row in plan), plan)
