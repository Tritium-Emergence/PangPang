"""Snapshot gzip and live stream frames.

The durable snapshot stays the authority. Byte checks use a synthetic workload.
"""
import gzip
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from pangpang.http import live_stream_frame, serve, stream_deltas_requested
from pangpang.service import Service
from pangpang.store import encode
from test_bot_runtime import config


class StreamFrameTests(unittest.TestCase):
    def test_a_growing_reply_sends_suffixes_and_a_restart_sends_the_full_text(self):
        text = ""
        sent = ""
        sent_rev = -1
        delta_bytes = 0
        full_bytes = 0
        for i in range(1, 201):
            text += "token "
            frame = live_stream_frame("turn-1", {"text": text, "rev": i}, sent, sent_rev, deltas=True)
            delta_bytes += len(encode(frame).encode())
            full_bytes += len(encode({"turn_id": "turn-1", "rev": i, "text": text}).encode())
            if i == 1:
                self.assertEqual(frame["text"], text)
                self.assertNotIn("delta", frame)
            else:
                self.assertEqual(frame["delta"], "token ")
                self.assertEqual(frame["base_rev"], i - 1)
                self.assertNotIn("text", frame)
            sent, sent_rev = text, i
        self.assertLessEqual(delta_bytes * 10, full_bytes, "delta=%s full=%s" % (delta_bytes, full_bytes))
        print("stream_delta=%d stream_full=%d ratio=%.2f" % (delta_bytes, full_bytes, full_bytes / delta_bytes))
        restarted = live_stream_frame("turn-1", {"text": "ok", "rev": 202}, sent, sent_rev, deltas=True)
        self.assertEqual(restarted["text"], "ok")
        self.assertNotIn("delta", restarted)

    def test_default_frames_keep_the_full_text(self):
        text = ""
        sent = ""
        sent_rev = -1
        for i in range(1, 6):
            text += "token "
            frame = live_stream_frame("turn-1", {"text": text, "rev": i}, sent, sent_rev)
            self.assertEqual(frame["text"], text)
            self.assertNotIn("delta", frame)
            self.assertNotIn("base_rev", frame)
            sent, sent_rev = text, i
        self.assertFalse(stream_deltas_requested(None))
        self.assertFalse(stream_deltas_requested({}))
        self.assertFalse(stream_deltas_requested({"deltas": ["true"]}))
        self.assertTrue(stream_deltas_requested({"deltas": ["1"]}))


class SnapshotByteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.app = Service(config(root), root / "data")
        self.token = "x" * 32
        self.server = serve(self.app, self.token, port=0)
        self.origin = "http://127.0.0.1:%d" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        req = urllib.request.Request(
            self.origin + "/api/v1/login", data=json.dumps({"token": self.token}).encode(),
            headers={"Origin": self.origin, "Content-Type": "application/json", "Idempotency-Key": "login"})
        self.client.open(req).close()

    def tearDown(self):
        time.sleep(0.2)
        self.server.shutdown()
        self.server.server_close()
        self.app.store.close()
        self.tmp.cleanup()

    def _get(self, path, headers=None):
        req = urllib.request.Request(self.origin + path, headers=headers or {})
        with self.client.open(req, timeout=30) as resp:
            return resp.status, dict(resp.headers), resp.read()

    def test_snapshot_gzip_is_the_same_document_and_at_least_ten_times_smaller(self):
        for i in range(1000):
            self.app.store.put("work", {
                "id": "work-%04d" % i, "owner_bot_id": "bot-main", "goal": ("deliverable %04d " % i) + ("x" * 240),
                "status": "active", "kind": "conversation", "created": 1_700_000_000 + i,
            })
        status, _headers, plain = self._get("/api/v1/snapshot")
        self.assertEqual(status, 200)
        status, headers, wired = self._get("/api/v1/snapshot", {"Accept-Encoding": "gzip"})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Encoding"), "gzip")
        inflated = gzip.decompress(wired)
        self.assertEqual(inflated, plain)
        self.assertLessEqual(len(wired) * 10, len(plain), "wire=%s plain=%s" % (len(wired), len(plain)))
        print("snapshot_plain=%d snapshot_gzip=%d ratio=%.2f" % (len(plain), len(wired), len(plain) / len(wired)))
        body = json.loads(plain)
        self.assertGreaterEqual(len(body["work"]), 1000)

    def test_message_gzip_is_opt_in_and_errors_are_not_compressed(self):
        self.app.store.put("message", {"id": "large", "bot_id": "bot-main", "content": "正文" * 500})
        path = "/api/v1/bots/bot-main/messages"
        _, headers, plain = self._get(path, {"Accept-Encoding": "gzip;q=0"})
        self.assertNotIn("Content-Encoding", headers)
        self.assertEqual(headers["Vary"], "Accept-Encoding")
        _, headers, wire = self._get(path, {"Accept-Encoding": "gzip"})
        self.assertEqual(headers["Content-Encoding"], "gzip")
        self.assertEqual(gzip.decompress(wire), plain)
        with self.assertRaises(urllib.error.HTTPError) as error:
            self._get("/api/v1/bots/absent/messages", {"Accept-Encoding": "gzip"})
        self.assertNotIn("Content-Encoding", error.exception.headers)

    def test_setup_gzip_negotiation_and_exact_content(self):
        for path in ("/", "/app.js", "/app.css", "/api/v1/setup/model-catalog?view=picker",
                     "/api/v1/setup/model-catalog", "/api/v1/snapshot"):
            with self.subTest(path=path):
                _, original, plain = self._get(path, {"Accept-Encoding": "br, gzip;q=0, *;q=1"})
                self.assertNotIn("Content-Encoding", original)
                _, headers, wire = self._get(path, {"Accept-Encoding": "br, GZip; q=0.8"})
                self.assertEqual(headers["Content-Encoding"], "gzip")
                self.assertEqual(headers["Vary"], "Accept-Encoding")
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertEqual(headers["Content-Security-Policy"], original["Content-Security-Policy"])
                self.assertEqual(int(headers["Content-Length"]), len(wire))
                self.assertEqual(gzip.decompress(wire), plain)
                self.assertLess(len(wire), len(plain))
        for path in ("/api/v1/setup/model-catalog?context_window_tokens=32000", "/api/v1/settings"):
            _, headers, _ = self._get(path, {"Accept-Encoding": "gzip"})
            self.assertNotIn("Content-Encoding", headers)

    def test_picker_keeps_every_choice_and_its_service_bounds(self):
        path = "/api/v1/setup/model-catalog"
        full = json.loads(self._get(path)[2])["providers"]
        picker = json.loads(self._get(path + "?view=picker")[2])["providers"]
        self.assertEqual(list(picker), list(full))
        fields = ("name", "api", "baseUrl", "reasoning", "thinkingLevelMap", "output_floor", "output_ceiling")
        for provider, rows in full.items():
            self.assertEqual(list(picker[provider]), list(rows))
            for name, model in rows.items():
                self.assertEqual(picker[provider][name], {k: model[k] for k in fields if k in model})

    def test_context_window_query_returns_only_custom_bounds(self):
        status, _, full = self._get("/api/v1/setup/model-catalog")
        self.assertEqual(status, 200)
        status, _, small = self._get("/api/v1/setup/model-catalog?context_window_tokens=32000")
        self.assertEqual(status, 200)
        body = json.loads(small)
        self.assertEqual(set(body), {"custom"})
        self.assertEqual(body["custom"]["output_ceiling"], 30976)
        self.assertEqual(body["custom"]["output_floor"], 4096)
        self.assertEqual(body["custom"]["fitted_output"], 8192)
        self.assertIn(b"providers", full)
        self.assertLessEqual(len(small) * 1000, len(full), "small=%s full=%s" % (len(small), len(full)))
        print("catalog_query=%d catalog_full=%d ratio=%.2f" % (len(small), len(full), len(full) / len(small)))
        self._reject_context_window("/api/v1/setup/model-catalog?context_window_tokens=3")
        self._reject_context_window("/api/v1/setup/model-catalog?context_window_tokens=")
        self._reject_context_window("/api/v1/setup/model-catalog?context_window_tokens")

    def _reject_context_window(self, path):
        req = urllib.request.Request(self.origin + path)
        try:
            self.client.open(req)
        except urllib.error.HTTPError as error:
            raw = error.read()
            self.assertEqual(error.code, 400)
            self.assertLess(len(raw), 1000, "bytes=%s" % len(raw))
            self.assertNotIn(b"providers", raw)
            payload = json.loads(raw.decode())
            self.assertEqual(payload["code"], "invalid_context_window")
            return
        self.fail("a missing or unusable context window must be rejected")

    def test_generic_settings_post_stays_closed(self):
        req = urllib.request.Request(
            self.origin + "/api/v1/settings", data=json.dumps({"model_max_concurrency": 1}).encode(),
            headers={"Origin": self.origin, "Content-Type": "application/json", "Idempotency-Key": "settings"})
        try:
            self.client.open(req)
            self.fail("settings post must stay closed")
        except urllib.error.HTTPError as error:
            self.assertEqual(error.code, 410)
            payload = json.loads(error.read().decode())
            self.assertEqual(payload["code"], "use_guided_model_and_conversational_setup")


if __name__ == "__main__":
    unittest.main()
