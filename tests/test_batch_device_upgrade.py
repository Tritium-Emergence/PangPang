"""Batch selection, independent results and the real operator HTTP boundary."""
import json
import subprocess
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import call, patch

import test_device_upgrade as fixture
from pangpang.store import Fault, assert_no_txn_io


class BatchDeviceUpgradeTests(unittest.TestCase):
    setUp = fixture.DeviceUpgradeHttpTests.setUp
    tearDown = fixture.DeviceUpgradeHttpTests.tearDown
    post = fixture.DeviceUpgradeHttpTests.post
    login = fixture.DeviceUpgradeHttpTests.login
    sync = fixture.DeviceUpgradeHttpTests.sync
    wait_for_command = fixture.DeviceUpgradeHttpTests.wait_for_command

    def add_device(self, name, *, transport="connector", online=True, **fields):
        self.app.execution.hosts[name] = {"id": name, "name": name, "transport": transport}
        self.app.store.put("device", {"id": name, "source": "git", "commit": "b" * 40, **fields})
        if online:
            self.app.broker._last_seen[name] = time.time()

    def call(self, **extra):
        with patch("pangpang.install_git.install_identity", return_value={"commit": fixture.TARGET}):
            return self.post("devices/upgrade", {"target_commit": fixture.TARGET, **extra})

    def test_server_selects_all_eligible_devices_ignoring_host_list(self):
        self.add_device("other")
        self.add_device("offline", online=False)
        self.add_device("local", transport="local")
        self.add_device("current", commit=fixture.TARGET)
        self.add_device("build", source="build")
        self.add_device("unknown-source", source=None)
        self.add_device("revoked", revoked=True)
        with patch.object(self.app, "device_upgrade", return_value={"status": "updated"}) as upgrade:
            status, payload = self.call(host_ids=["local"], bot_id="bot-main")
        self.assertEqual(status, 200)
        self.assertEqual([r["host_id"] for r in payload["results"]], [fixture.HOST, "other"])
        self.assertEqual([call.args for call in upgrade.call_args_list], [
            (fixture.HOST, {"target_commit": fixture.TARGET}), ("other", {"target_commit": fixture.TARGET})])

    def test_device_selection_spans_all_store_pages(self):
        for i in range(1005):
            self.add_device("pc-" + str(i))
        with patch.object(self.app, "device_upgrade", return_value={"status": "updated"}) as upgrade:
            status, payload = self.call()
        self.assertEqual(status, 200)
        self.assertEqual(upgrade.call_count, 1006)
        self.assertEqual(len(payload["results"]), 1006)
        self.assertIn("pc-1004", [row["host_id"] for row in payload["results"]])

    def test_one_failure_never_stops_the_remaining_devices(self):
        outcomes = [Fault("git_fetch_failed"), Fault("upgrade_blocked_active_runs"),
                    Fault("connector_operation_pending"), Fault("connector_offline"),
                    {"status": "already_current"}, {"status": "updated", "restarting": True},
                    {}, RuntimeError("unexpected")]
        for i in range(1, len(outcomes)):
            self.add_device("pc-" + str(i))
        with patch.object(self.app, "device_upgrade", side_effect=outcomes) as upgrade:
            status, payload = self.call()
        self.assertEqual(status, 200)
        self.assertEqual(upgrade.call_count, len(outcomes))
        self.assertEqual([r["status"] for r in payload["results"]],
                         ["failed", "blocked", "unconfirmed", "skipped", "already_current", "updated", "unconfirmed", "failed"])

    def test_stale_confirmation_does_not_upgrade_a_different_commit(self):
        with patch.object(self.app, "device_upgrade") as upgrade:
            status, payload = self.call(target_commit="b" * 40)
        self.assertEqual((status, payload["code"]), (409, "cloud_upgrade_target_changed"))
        upgrade.assert_not_called()

    def test_no_candidates_means_no_upgrade(self):
        device = self.app.store.get("device", fixture.HOST)
        self.app.store.put("device", dict(device, commit=fixture.TARGET))
        with patch.object(self.app, "device_upgrade") as upgrade:
            status, payload = self.call()
        self.assertEqual((status, payload["results"]), (200, []))
        upgrade.assert_not_called()

    def test_cloud_tracking_is_checked_once_for_the_whole_batch(self):
        self.add_device("second")
        with patch.object(self.app, "device_upgrade", return_value={"status": "updated"}):
            self.call()
        self.tracking_mock.assert_called_once_with(fixture.TARGET)

    def test_cloud_preflight_failure_is_not_retried_for_every_device(self):
        self.add_device("second")
        self.tracking_mock.side_effect = Fault("git_fetch_failed")
        with patch.object(self.app, "device_upgrade") as upgrade:
            status, payload = self.call()
        self.assertEqual(status, 200)
        self.assertEqual([r["status"] for r in payload["results"]], ["failed", "failed"])
        self.assertEqual([(r["code"], r["stage"]) for r in payload["results"]],
                         [("git_fetch_failed", "cloud_preflight")] * 2)
        self.tracking_mock.assert_called_once()
        upgrade.assert_not_called()

    def test_unexpected_preflight_failure_is_logged_once_and_preserves_diagnostics(self):
        self.add_device("second")
        self.tracking_mock.side_effect = RuntimeError("private diagnostic detail")
        with patch.object(self.app, "device_upgrade") as upgrade:
            with self.assertLogs("pangpang.device_upgrades", level="ERROR") as logs:
                status, payload = self.call()
        self.assertEqual(status, 200)
        self.assertEqual([(r["code"], r["stage"]) for r in payload["results"]],
                         [("cloud_upgrade_preflight_failed", "cloud_preflight")] * 2)
        self.tracking_mock.assert_called_once()
        upgrade.assert_not_called()
        self.assertEqual(len(logs.records), 1)
        self.assertIn(fixture.TARGET, logs.output[0])
        self.assertIn("RuntimeError: private diagnostic detail", logs.output[0])
        self.assertNotIn("private diagnostic detail", json.dumps(payload))

    def test_real_tracking_fetch_timeout_is_shared_and_never_enqueues_commands(self):
        self.add_device("second")
        self.add_device("third")
        # Exercise the real ancestor check and plan, replacing only git I/O.
        self.tracking.stop()
        with patch("pangpang.install_git.install_root", return_value=self.root), \
             patch("pangpang.install_git.tracking_ref", return_value=("origin", "main")), \
             patch("pangpang.install_git._git", side_effect=[
                 subprocess.CompletedProcess([], 0, stdout=fixture.TARGET, stderr=""),
                 subprocess.TimeoutExpired("git fetch", 120, stderr=b"private transport detail"),
             ]) as git:
            with self.assertLogs("pangpang.device_upgrades", level="INFO") as logs:
                status, payload = self.call()
        self.assertEqual(status, 200)
        self.assertEqual(payload["target_commit"], fixture.TARGET)
        self.assertEqual([(r["status"], r["code"], r["stage"]) for r in payload["results"]],
                         [("failed", "git_fetch_timeout", "cloud_preflight")] * 3)
        self.assertEqual(git.call_args_list, [
            call(self.root, ["rev-parse", "HEAD"], timeout=5),
            call(self.root, ["fetch", "--no-tags", "--", "origin", "main"], timeout=120),
        ])
        self.assertEqual(self.app.store.find("command"), [])
        self.assertEqual(len(logs.records), 3)
        for line in logs.output:
            self.assertIn("stage=cloud_preflight code=git_fetch_timeout", line)
        self.assertNotIn("private transport detail", json.dumps(payload))

    def test_unexpected_device_failure_is_logged_without_leaking_exception_to_client(self):
        with patch.object(self.app, "device_upgrade", side_effect=TypeError("private diagnostic detail")):
            with self.assertLogs("pangpang.device_upgrades", level="ERROR") as logs:
                status, payload = self.call()
        self.assertEqual(status, 200)
        self.assertEqual(payload["results"][0]["code"], "device_upgrade_failed")
        self.assertEqual(payload["results"][0]["stage"], "device")
        self.assertIn("host=" + fixture.HOST, logs.output[0])
        self.assertIn("TypeError: private diagnostic detail", logs.output[0])
        self.assertNotIn("private diagnostic detail", json.dumps(payload))

    def test_overlapping_batch_requests_do_not_enqueue_twice(self):
        with self.app.broker.upgrade_batch_lock:
            status, payload = self.call()
        self.assertEqual((status, payload["code"]), (409, "device_upgrade_in_progress"))
        self.assertEqual(self.app.store.find("command"), [])

    def test_pending_upgrade_is_reported_without_duplicate_command(self):
        command = self.app.broker.enqueue(fixture.HOST, "upgrade", {"target_commit": fixture.TARGET})
        self.assertTrue(self.app.broker.devices()[0]["upgrade_pending"])
        with patch.object(self.app, "device_upgrade") as upgrade:
            status, payload = self.call()
        self.assertEqual(status, 200)
        self.assertEqual(payload["results"][0]["status"], "unconfirmed")
        upgrade.assert_not_called()
        self.app.store.put("command", dict(command, status="done"))
        self.assertFalse(self.app.broker.devices()[0]["upgrade_pending"])

    def test_device_token_or_bot_id_cannot_authorize_batch(self):
        for token in (None, fixture.DEVICE_KEY):
            headers = {"Content-Type": "application/json", "Origin": self.origin}
            if token:
                headers["Authorization"] = "Bearer " + token
            req = urllib.request.Request(self.origin + "/api/v1/devices/upgrade",
                                         data=json.dumps({"bot_id": "bot-main"}).encode(), headers=headers)
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(caught.exception.code, 401)
        self.assertEqual(self.app.store.find("command"), [])

    def test_single_and_batch_overlap_reserves_only_one_command(self):
        for batch_first in (True, False):
            with self.subTest(batch_first=batch_first):
                outcome = {}
                single = lambda: self.post("devices/" + fixture.HOST + "/upgrade", {"target_commit": fixture.TARGET})
                first, second = (self.call, single) if batch_first else (single, self.call)
                thread = threading.Thread(target=lambda: outcome.update(response=first()), daemon=True)
                thread.start()
                command = self.wait_for_command()
                try:
                    status, payload = second()
                    if batch_first:
                        self.assertEqual((status, payload["code"]), (409, "connector_operation_pending"))
                    else:
                        self.assertEqual((status, payload["results"][0]["status"]), (200, "unconfirmed"))
                    active = [row for row in self.app.store.find("command", action="upgrade")
                              if row["status"] in ("pending", "delivered")]
                    self.assertEqual([row["id"] for row in active], [command["id"]])
                finally:
                    self.sync(reports=[{"id": command["id"], "result": {"status": "updated"}}])
                    thread.join(timeout=10)
                self.assertFalse(thread.is_alive())
                self.assertEqual(outcome["response"][0], 200)

    def test_real_sync_can_complete_batch_while_http_request_waits(self):
        outcome = {}
        with patch("pangpang.install_git.install_identity", return_value={"commit": fixture.TARGET}):
            thread = threading.Thread(target=lambda: outcome.update(response=self.call()), daemon=True)
            thread.start()
            command = self.wait_for_command()
            self.sync(reports=[{"id": command["id"], "result": {"status": "updated", "restarting": True}}])
            thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        status, payload = outcome["response"]
        self.assertEqual(status, 200)
        self.assertEqual(payload["results"][0]["status"], "updated")
        assert_no_txn_io("after_batch")


if __name__ == "__main__":
    unittest.main()
