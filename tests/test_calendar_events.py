"""Durable, operator-only calendar event CRUD and stale-write protection."""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from test_bot_runtime import config
from pangpang.http import serve
from pangpang.service import Service
from pangpang.store import Fault


class CalendarFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.app = Service(config(self.root), self.root / "data")
        self.body = {"title": "发布准备", "all_day": True, "start": "2026-12-05", "end": "2026-12-07"}

    def tearDown(self):
        self.app.store.close()
        self.tmp.cleanup()

class CalendarEventsTests(CalendarFixture):
    def test_create_restart_update_delete_and_project_independence(self):
        project = self.app.create_project("bot-main", {"title": "P"})
        self.app.set_project_target_date(project["id"], {"target_date": "2026-12-20"})
        event = self.app.save_calendar_event({**self.body, "project_id": project["id"]})
        self.app.store.close()
        self.app = Service(config(self.root), self.root / "data")
        self.assertEqual(self.app.calendar_events()[0]["id"], event["id"])
        updated = self.app.save_calendar_event({**event, "title": "已改", "all_day": False,
            "start": "2026-12-05T23:00", "end": "2026-12-06T00:00"}, event["id"])
        self.assertEqual(updated["timezone"], "Asia/Shanghai")
        self.assertEqual(updated["revision"], event["revision"] + 1)
        self.app.delete_calendar_event(event["id"], {"revision": updated["revision"]})
        self.assertEqual(self.app.calendar_events(), [])
        self.assertEqual(self.app.store.get("project", project["id"])["target_date"], "2026-12-20")
        with self.assertRaises(Fault):
            self.app.save_calendar_event(updated, event["id"])

    def test_stale_edit_and_delete_cannot_overwrite_newer_event(self):
        event = self.app.save_calendar_event(self.body)
        current = self.app.save_calendar_event({**event, "title": "newer"}, event["id"])
        for action in (lambda: self.app.save_calendar_event(event, event["id"]),
                       lambda: self.app.delete_calendar_event(event["id"], {"revision": event["revision"]})):
            with self.assertRaises(Fault) as caught:
                action()
            self.assertEqual(caught.exception.code, "state_conflict")
        self.assertEqual(self.app.calendar_events()[0]["title"], "newer")
        with self.assertRaises(Fault):
            self.app.delete_calendar_event(current["id"], {"revision": True})

    def test_validation_rejects_impossible_dates_ranges_and_unbounded_text(self):
        bads = [{"title": " "}, {"title": "a" * 201}, {"description": "a" * 4001}, {"all_day": 1},
                {"start": "2026-02-30"}, {"start": "0000-01-01"}, {"end": "2026-12-04"},
                {"all_day": False, "start": "2026-12-05T09:00", "end": "2026-12-05T09:00"},
                {"all_day": False, "start": "2026-12-05T25:00", "end": "2026-12-06T10:00"},
                {"all_day": False, "start": "2026-12-05T09:00Z", "end": "2026-12-05T10:00Z"},
                {"project_id": "missing"}]
        for change in bads:
            with self.subTest(change=change), self.assertRaises(Fault):
                self.app.save_calendar_event({**self.body, **change})
        self.assertEqual(self.app.calendar_events(), [])
        self.app.save_calendar_event({**self.body, "start": "2028-02-29", "end": "2028-02-29"})

    def test_active_list_does_not_silently_truncate_at_generic_store_limit(self):
        with self.app.store.atomic():
            for i in range(1001):
                self.app.store.put("calendar_event", {"id": "event-" + str(i), "deleted": False, **self.body})
            self.app.store.put("calendar_event", {"id": "deleted", "deleted": True, **self.body})
        events = self.app.calendar_events()
        self.assertEqual(len(events), 1001)
        self.assertIn("event-1000", {e["id"] for e in events})


class CalendarEventsHttpTests(CalendarFixture):
    def setUp(self):
        super().setUp()
        self.token = "c" * 32
        self.server = serve(self.app, self.token, port=0)
        self.origin = "http://127.0.0.1:%d" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close()
        super().tearDown()

    def request(self, path, body=None, *, auth=True, key="create"):
        headers = {"Content-Type": "application/json", "Idempotency-Key": key}
        if auth:
            headers["Authorization"] = "Bearer " + self.token
        req = urllib.request.Request(self.origin + "/api/v1/" + path,
            data=None if body is None else json.dumps(body).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_operator_crud_idempotency_snapshot_and_stale_revision(self):
        status, event = self.request("calendar-events", self.body)
        self.assertEqual(status, 200)
        self.assertEqual(self.request("calendar-events", self.body)[1]["id"], event["id"])
        self.assertEqual(len(self.request("snapshot")[1]["calendar_events"]), 1)
        path = "calendar-events/" + event["id"]
        status, updated = self.request(path, {**event, "title": "new"}, key="edit")
        self.assertEqual(status, 200)
        self.assertEqual(self.request(path, event, key="stale")[0], 409)
        self.assertEqual(self.request(path + "/delete", {"revision": event["revision"]}, key="old-delete")[0], 409)
        self.assertEqual(self.request(path + "/delete", {"revision": updated["revision"]}, key="delete")[0], 200)
        self.assertEqual(self.request("calendar-events")[1], [])

    def test_unauthenticated_read_create_update_delete_are_rejected(self):
        event = self.app.save_calendar_event(self.body)
        path = "calendar-events/" + event["id"]
        for route, body in (("calendar-events", None), ("calendar-events", self.body),
                            (path, {**event, "bot_id": "bot-main"}), (path + "/delete", {"revision": event["revision"]})):
            self.assertEqual(self.request(route, body, auth=False)[0], 401)
        self.assertEqual(len(self.app.calendar_events()), 1)


if __name__ == "__main__":
    unittest.main()
