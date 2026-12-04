"""Optional user-set project target date (YYYY-MM-DD) for the overview calendar."""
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

BLOCKED, PAUSED = project_status.STATUSES[2], project_status.STATUSES[1]


class ProjectTargetDateTests(unittest.TestCase):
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

    def set_date(self, value):
        return self.app.set_project_target_date(self.project["id"], {"target_date": value})

    def test_new_project_has_no_target_date(self):
        self.assertNotIn("target_date", self.project)

    def test_user_can_set_change_and_clear(self):
        self.assertEqual(self.set_date("2026-12-10")["target_date"], "2026-12-10")
        self.assertEqual(self.stored()["target_date"], "2026-12-10")
        self.set_date("2026-12-18")
        self.assertEqual(self.stored()["target_date"], "2026-12-18")
        self.set_date(None)
        self.assertNotIn("target_date", self.stored())

    def test_only_yyyy_mm_dd_is_accepted(self):
        for bad in ("2026-12-10T00:00:00Z", "2026-12-10 00:00", "20261210", "2026-13-01",
                    "2026-02-30", "2026-12-1", "", 20261210, 1.5, True, ["2026-12-10"]):
            with self.assertRaises(Fault, msg=repr(bad)) as caught:
                self.set_date(bad)
            self.assertEqual(caught.exception.code, "invalid_project_target_date")
        with self.assertRaises(Fault) as caught:
            self.app.set_project_target_date(self.project["id"], {})
        self.assertEqual(caught.exception.code, "invalid_project_target_date")
        self.assertNotIn("target_date", self.stored())

    def test_target_date_and_status_do_not_overwrite_each_other(self):
        self.set_date("2026-12-10")
        self.app.set_project_status(self.project["id"], {"status": BLOCKED})
        self.assertEqual(self.stored()["target_date"], "2026-12-10")
        self.set_date("2026-12-11")
        self.assertEqual(self.stored()["status"], BLOCKED)
        self.set_date(None)
        self.assertEqual(self.stored()["status"], BLOCKED)

    def test_stale_dreaming_copy_does_not_drop_target_date(self):
        stale = self.stored()
        self.set_date("2026-12-10")
        project_status.update_project_fields(self.app.store, stale["id"],
                                             updates={"dreamed_at": 1.0}, remove=("dream_alert",))
        self.assertEqual(self.stored()["target_date"], "2026-12-10")

    def test_dreaming_outcome_keeps_target_date(self):
        self.set_date("2026-12-10")
        work = {"id": "work-dream", "project_id": self.project["id"], "kind": "dreaming", "status": "active"}
        self.app.store.put("work", work)
        dreaming._mark_approval(self.app, self.project["id"])
        self.assertEqual(self.stored()["target_date"], "2026-12-10")

    def test_date_is_not_derived_from_work_titles_or_activity(self):
        sent = self.app.send_project(self.project["id"], {"text": "2026-12-20 前交付"}, "k1")
        work = self.app.store.get("work", sent["work_id"])
        work["goal"] = "截止 2026-12-20"
        self.app.store.put("work", work)
        self.app.set_project_status(self.project["id"], {"status": PAUSED})
        self.assertNotIn("target_date", self.stored())

    def test_create_project_ignores_target_date_in_body(self):
        other = self.app.create_project("bot-main", {"title": "Q", "target_date": "2026-12-10"})
        self.assertNotIn("target_date", self.app.store.get("project", other["id"]))


class ProjectTargetDateHttpTests(unittest.TestCase):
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

    def post(self, body, headers, key="k"):
        req = urllib.request.Request(
            self.origin + "/api/v1/projects/%s/target-date" % self.project["id"],
            data=json.dumps(body).encode(), method="POST",
            headers=dict({"Content-Type": "application/json", "Idempotency-Key": key}, **headers))
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def stored(self):
        return self.app.store.get("project", self.project["id"])

    def test_user_console_can_set_and_clear(self):
        auth = {"Authorization": "Bearer " + self.token}
        status, body = self.post({"target_date": "2026-12-10"}, auth)
        self.assertEqual((status, body["target_date"]), (200, "2026-12-10"))
        status, body = self.post({"target_date": None}, auth, key="k2")
        self.assertEqual(status, 200)
        self.assertNotIn("target_date", self.stored())

    def test_unauthenticated_caller_cannot_set_or_clear_even_with_bot_id(self):
        self.app.set_project_target_date(self.project["id"], {"target_date": "2026-12-10"})
        for headers in ({}, {"Authorization": "Bearer " + "d" * 32}):
            status, _ = self.post({"target_date": "2026-12-25", "bot_id": "bot-main"}, headers)
            self.assertEqual(status, 401)
            status, _ = self.post({"target_date": None, "bot_id": "bot-main"}, headers)
            self.assertEqual(status, 401)
        self.assertEqual(self.stored()["target_date"], "2026-12-10")

    def test_no_bot_facing_target_date_tool(self):
        from pangpang import runtime
        names = [(t.get("function") or {}).get("name") or "" for t in runtime.TOOLS]
        self.assertIn("catalog", names)
        self.assertFalse([n for n in names if n and "target" in n])


if __name__ == "__main__":
    unittest.main()
