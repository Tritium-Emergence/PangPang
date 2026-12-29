"""Deterministic timing tests for live and durable SSE, without wall-clock budgets."""
import io
import json
import unittest
from unittest.mock import Mock, patch

from pangpang.attention import work_progress_phase
from pangpang.http import _annotate_snapshot_work, serve


class StreamCadenceTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.app = Mock()
        self.stop = Mock()
        self.stop.is_set.return_value = False
        self.stop.wait.side_effect = self.advance
        with patch("pangpang.http.threading") as threads:
            threads.Event.return_value = self.stop
            server = serve(self.app, "x" * 32, port=0)
        self.addCleanup(server.server_close)
        clock = self.enterContext(patch("pangpang.http.time"))
        clock.monotonic.side_effect = lambda: self.now
        handler = server.RequestHandlerClass
        self.stream = handler.__new__(handler)
        self.stream.connection = Mock()
        self.stream.wfile = io.BytesIO()
        self.stream.session_id = None
        self.stream.request_version = "HTTP/1.1"
        self.stream.command = "GET"
        self.stream.requestline = "GET / HTTP/1.1"

    def advance(self, seconds):
        self.now += seconds

    def test_initial_replay_and_unrelated_wakes_still_limit_snapshot_reads(self):
        for initial in (False, True):
            signal = Mock()
            signal.version.side_effect = range(4)
            def wake(since, timeout):
                self.advance([0, .025, .150][since])
                return True
            signal.wait.side_effect = wake
            sent = {}
            stream = self.stream.stream_updates(signal, live_sent=sent)
            next(stream)
            start = self.now
            if initial:
                sent["turn"] = {"rev": 1}
            next(stream)
            self.assertAlmostEqual(self.now - start, .12 if initial else 0)
            start = self.now
            next(stream)
            self.assertAlmostEqual(self.now - start, .145)
            next(stream)
            self.assertAlmostEqual(self.now - start, .295)
            stream.close()

    def test_idle_heartbeat_does_not_delay_text_or_duplicate_done(self):
        signal = self.app.live_changes
        signal.version.side_effect = [0, 1, 1, 2, 3, 4]
        def wake(since, timeout):
            if since == 1 and self.now < 5:
                self.advance(timeout)
                return False
            if since == 3:
                self.stop.is_set.return_value = True
            return True
        signal.wait.side_effect = wake
        reads = []
        def snapshot(bot_id):
            reads.append(round(self.now, 3))
            if len(reads) == 1:
                return {}
            done = len(reads) >= 4
            return {("turn", 1): {"text": "ab" if done else "a",
                                  "rev": 2 if done else 1, "done": done}}
        self.app.snapshot_deltas.side_effect = snapshot
        self.stream.live_stream({"deltas": ["1"]}, bot_id="bot")
        self.assertEqual(reads, [0, 0, 5, 5, 5.12])
        body = self.stream.wfile.getvalue()
        self.assertEqual(body.count(b": heartbeat"), 1)
        frames = [json.loads(line[6:]) for line in body.splitlines() if line.startswith(b"data: ")]
        self.assertEqual(frames, [{"turn_id": "turn", "text": "a", "rev": 1},
                                  {"turn_id": "turn", "delta": "b", "rev": 2, "base_rev": 1},
                                  {"turn_id": "turn", "done": True}])

    def test_durable_events_keep_full_coalescing_delay(self):
        signal = self.app.event_changes
        signal.wait.return_value = True
        stream = self.stream.stream_updates(signal)
        next(stream)
        self.advance(1)
        next(stream)
        self.assertAlmostEqual(self.now, 1.12)
        stream.close()


class SnapshotProgressTests(unittest.TestCase):
    def test_mixed_facts_match_full_scan_and_keep_attention_fallback(self):
        work = [{"id": i, "status": "delivered" if i == 2 else "active"} for i in range(5)]
        tasks = [{"work_id": wid, "reachability": {"phase": phase}} for wid, phase in
                 [(0, "dispatched"), (1, "dispatched"), (2, "unreachable"),
                  (3, "active"), (0, "unreachable"), (9, "unreachable")]]
        tasks.append({"work_id": 4})
        expected = [work_progress_phase(w, tasks) for w in work]
        _annotate_snapshot_work(work, {0: "working"}, tasks, False)
        self.assertEqual([w.get("progress_phase") for w in work], expected)
        self.assertEqual([w["attention"] for w in work], ["working"] + ["unknown"] * 4)
