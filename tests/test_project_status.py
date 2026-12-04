"""User-set project status: transitions, reopen, append-only history, user-only API."""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from test_bot_runtime import config
from pangpang import dreaming, project_status
from pangpang.http import serve
from pangpang.service import Service
from pangpang.store import Fault

ACTIVE, PAUSED, BLOCKED, DONE, ARCHIVED = project_status.STATUSES


class ProjectStatusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.app = Service(config(self.root), self.root / "data")
        self.project = self.app.create_project("bot-main", {"title": "P"})

    def tearDown(self):
        self.app.store.close()
        self.tmp.cleanup()

    def stored(self):
        return self.app.store.get("project", self.project["id"])

    def history(self):
        rows = self.app.store.find(project_status.HISTORY_KIND, limit=1000)
        return [r for r in rows if r["project_id"] == self.project["id"]]

    def set(self, status, **extra):
        return self.app.set_project_status(self.project["id"], dict(extra, status=status))

    def test_new_project_has_no_stored_status_and_reads_as_active(self):
        self.assertNotIn("status", self.project)
        self.assertEqual(project_status.effective_status(self.stored()), ACTIVE)
        # Reading does not migrate.
        self.assertNotIn("status", self.stored())

    def test_first_explicit_change_persists_default_as_from(self):
        self.set(PAUSED, reason="等素材")
        self.assertEqual(self.stored()["status"], PAUSED)
        rows = self.history()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["from"], rows[0]["to"], rows[0]["reason"]), (ACTIVE, PAUSED, "等素材"))
        self.assertIsInstance(rows[0]["time"], float)

    def test_explicit_active_on_unset_project_persists_without_history(self):
        self.set(ACTIVE)
        self.assertEqual(self.stored()["status"], ACTIVE)
        self.assertEqual(self.history(), [])

    def test_invalid_status_is_rejected_including_abandoned(self):
        for bad in ("放弃", "killed", "", None, 3):
            with self.assertRaises(Fault) as caught:
                self.set(bad)
            self.assertEqual(caught.exception.code, "invalid_project_status")
        self.assertNotIn("status", self.stored())
        self.assertEqual(self.history(), [])

    def test_transitions_append_history_and_never_rewrite_it(self):
        self.set(BLOCKED)
        first = self.history()
        self.set(PAUSED)
        self.set(DONE)
        rows = self.history()
        self.assertEqual([(r["from"], r["to"]) for r in rows],
                         [(ACTIVE, BLOCKED), (BLOCKED, PAUSED), (PAUSED, DONE)])
        self.assertEqual(rows[0], first[0])
        self.assertEqual(len({r["id"] for r in rows}), 3)

    def test_reopen_done_and_archived_restore_last_pre_terminal_status(self):
        self.set(BLOCKED)
        self.set(DONE)
        reopened = self.app.set_project_status(self.project["id"], {"reopen": True})
        self.assertEqual(reopened["status"], BLOCKED)
        self.set(PAUSED)
        self.set(DONE)
        self.set(ARCHIVED, reason="先收起来")
        reopened = self.app.set_project_status(self.project["id"], {"reopen": True})
        self.assertEqual(reopened["status"], PAUSED)
        self.assertEqual([(r["from"], r["to"]) for r in self.history()], [
            (ACTIVE, BLOCKED), (BLOCKED, DONE), (DONE, BLOCKED),
            (BLOCKED, PAUSED), (PAUSED, DONE), (DONE, ARCHIVED), (ARCHIVED, PAUSED),
        ])
        self.assertEqual(self.history()[5]["reason"], "先收起来")

    def test_reopen_archived_project_that_never_had_status_returns_active(self):
        self.set(ARCHIVED)
        reopened = self.app.set_project_status(self.project["id"], {"reopen": True})
        self.assertEqual(reopened["status"], ACTIVE)

    def test_reopen_requires_done_or_archived(self):
        self.set(PAUSED)
        with self.assertRaises(Fault) as caught:
            self.app.set_project_status(self.project["id"], {"reopen": True})
        self.assertEqual(caught.exception.code, "project_not_reopenable")
        self.assertEqual(self.stored()["status"], PAUSED)

    def test_history_and_status_commit_in_one_transaction(self):
        original = self.app.store.put

        def failing_put(kind, obj, expected=None):
            if kind == project_status.HISTORY_KIND:
                raise RuntimeError("history write failed")
            return original(kind, obj, expected)

        self.app.store.put = failing_put
        try:
            with self.assertRaises(RuntimeError):
                self.set(BLOCKED)
        finally:
            self.app.store.put = original
        self.assertNotIn("status", self.stored())
        self.assertEqual(self.history(), [])

    def test_stale_dreaming_copy_does_not_drop_user_status(self):
        stale = self.stored()  # dreaming read the project before the user changed it
        self.set(BLOCKED)
        project_status.update_project_fields(self.app.store, stale["id"],
                                             updates={"dreamed_at": 1.0}, remove=("dream_alert",))
        self.assertEqual(self.stored()["status"], BLOCKED)
        self.assertEqual(self.stored()["dreamed_at"], 1.0)

    def test_dreaming_outcome_keeps_user_status(self):
        self.set(PAUSED)
        work = {"id": "work-dream", "project_id": self.project["id"], "kind": "dreaming", "status": "active"}
        self.app.store.put("work", work)
        dreaming._mark_approval(self.app, self.project["id"])
        self.assertEqual(self.stored()["status"], PAUSED)
        self.assertEqual(self.stored()["dream_alert"]["kind"], "needs_approval")

    def test_status_does_not_touch_room_or_work(self):
        sent = self.app.send_project(self.project["id"], {"text": "开始"}, "k1")
        before = self.app.store.get("work", sent["work_id"])
        self.set(ARCHIVED)
        after = self.app.store.get("work", sent["work_id"])
        self.assertEqual(before, after)
        from pangpang import project_room
        project = self.stored()
        self.assertFalse(project_room.room_closed(self.app, after, project))


class ProjectStatusHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.app = Service(config(root), root / "data")
        self.token = "x" * 32
        self.server = serve(self.app, self.token, port=0)
        self.origin = "http://127.0.0.1:%d" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.project = self.app.create_project("bot-main", {"title": "P"})

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.app.store.close()
        self.tmp.cleanup()

    def post(self, body, headers):
        req = urllib.request.Request(
            self.origin + "/api/v1/projects/%s/status" % self.project["id"],
            data=json.dumps(body).encode(), method="POST",
            headers=dict({"Content-Type": "application/json", "Idempotency-Key": "k"}, **headers))
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_user_console_can_change_status(self):
        status, body = self.post({"status": BLOCKED}, {"Authorization": "Bearer " + self.token})
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], BLOCKED)

    def test_unauthenticated_caller_cannot_change_status_even_with_bot_id(self):
        status, body = self.post({"status": ARCHIVED, "bot_id": "bot-main"}, {})
        self.assertEqual(status, 401)
        status, _ = self.post({"status": ARCHIVED, "bot_id": "bot-main"},
                              {"Authorization": "Bearer " + "d" * 32})
        self.assertEqual(status, 401)
        self.assertNotIn("status", self.app.store.get("project", self.project["id"]))
        self.assertEqual(self.app.store.find(project_status.HISTORY_KIND), [])

    def test_body_bot_id_is_not_recorded_as_actor(self):
        status, _ = self.post({"status": PAUSED, "bot_id": "bot-main"}, {"Authorization": "Bearer " + self.token})
        self.assertEqual(status, 200)
        row = self.app.store.find(project_status.HISTORY_KIND)[0]
        self.assertNotIn("bot_id", row)


if __name__ == "__main__":
    unittest.main()
