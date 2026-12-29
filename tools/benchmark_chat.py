"""Offline chat benchmarks. From a source checkout after npm ci, run
PYTHONPATH=.:tests python tools/benchmark_chat.py

For A/B runs use the same script with each checkout as the current directory.
Only synthetic data, temporary stores and loopback HTTP endpoints are used.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sqlite3
from statistics import median
import tempfile
import threading
from time import perf_counter, sleep
import urllib.request
from unittest.mock import patch

from pangpang.http import serve
from pangpang.runtime import Runtime
from pangpang.service import Service
from test_bot_runtime import config
from test_model_protocol import Endpoint


def report(name, samples):
    ms = [1000 * s for s in samples]
    print(f"{name} n={len(ms)} median={median(ms):.3f} ms range={min(ms):.3f}..{max(ms):.3f}", flush=True)


def history(n):
    """Measure sending and finishing on one Work, excluding the artificial claim."""
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        app = Service(config(root), root / "data")
        st = app.store
        stack.callback(st.close)
        initial = app.send("bot-main", {"text": "start"}, "start")
        wid = initial["work_id"]
        template = st.get("turn", initial["turn_id"])
        template["status"] = "done"
        st.put("turn", template)
        payload = [{"role": "system", "content": "T" * 32768}]
        with st.atomic():
            for i in range(n):
                tid = f"turn-{i}"
                st.put("turn", dict(template, id=tid, history=payload))
                for role in ("user", "assistant"):
                    msg = {"id": f"m-{i}-{role}", "work_id": wid, "kind": role, "stream_id": "tab",
                           "from": "user" if role == "user" else "bot-main",
                           "bot_id": "bot-main", "content": "M" * 1024}
                    st.put("message", app._stamp_message(msg, consumed_by_turn_id=tid if role == "user" else None))
        samples = []
        for i in range(13):
            start = perf_counter()
            sent = app.send("bot-main", {"text": "next", "work_id": wid}, f"next-{i}")
            submitted = perf_counter()
            turn = st.get("turn", sent["turn_id"])
            turn = st.put("turn", dict(turn, status="running"))
            claimed = perf_counter()
            app.finish_turn(turn, "Done")
            finished = perf_counter()
            assert st.get("work", wid)["status"] == "delivered"
            assert st.get("turn", turn["id"])["status"] == "done"
            samples.append((submitted - start) + (finished - claimed))
        report(f"history={n} send + finish", samples[2:])


def streaming(app, client, api):
    for i in range(21):
        app.store.put("turn", {"id": f"frame-{i}", "bot_id": "bot-main", "work_id": "bench"})
    samples = []
    ready = threading.Event()
    wait = app.live_changes.wait

    def waiting(version, timeout):
        ready.set()
        return wait(version, timeout)

    with patch.object(app.live_changes, "wait", waiting):
        with client.open(api + "bots/bot-main/stream?deltas=1", timeout=5) as response:
            assert response.readline() == b"retry: 1000\n"
            assert response.readline() == b"\n"
            assert ready.wait(2)
            for i in range(21):
                turn = f"frame-{i}"
                sleep(.15)
                start = perf_counter()
                app.record_delta(turn, 1, "hello", 1)
                while True:
                    line = response.readline()
                    assert line
                    if line.startswith(b"data: "):
                        samples.append(perf_counter() - start)
                        frame = json.loads(line[6:])
                        assert frame["turn_id"] == turn and frame["text"] == "hello"
                        break
    report("idle SSE record_delta to first data line", samples[1:])

    with app.store.atomic():
        for i in range(1000):
            wid = f"work-{i:04d}"
            app.store.put("work", {"id": wid, "owner_bot_id": "bot-main", "goal": "bench", "status": "active"})
            app.store.put("task", {"id": f"task-{i}", "work_id": wid, "owner_bot_id": "bot-main",
                                   "status": "unknown", "reachability": {"phase": "unreachable"}})
    samples = []
    for _ in range(10):
        start = perf_counter()
        with client.open(api + "snapshot", timeout=10) as response:
            body = response.read()
        samples.append(perf_counter() - start)
        data = json.loads(body)
        assert len(data["work"]) == len(data["tasks"]) == 1000
        assert all(w["progress_phase"] == "unreachable" for w in data["work"])
    report("HTTP snapshot of 1000 Works and 1000 tasks", samples[1:])


def loopback(frames=False):
    def respond(payload, number):
        sleep(.05)
        return {"content": "ok" if payload.get("tools") else '{"choice":"CURRENT"}'}

    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        endpoint = Endpoint(respond)
        stack.callback(endpoint.close)
        cfg = config(root)
        cfg["models"][0]["endpoint"] = endpoint.url
        app = Service(cfg, root / "data")
        stack.callback(app.store.close)
        token = "x" * 32
        server = serve(app, token, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        stack.callback(thread.join)
        stack.callback(server.server_close)
        stack.callback(server.shutdown)
        origin = f"http://127.0.0.1:{server.server_port}"
        api = origin + "/api/v1/"
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor())

        def post(path, body, key):
            req = urllib.request.Request(api + path, data=json.dumps(body).encode(),
                                         headers={"Origin": origin, "Idempotency-Key": key,
                                                  "Content-Type": "application/json"})
            with client.open(req, timeout=18) as response:
                return json.load(response)

        post("login", {"token": token}, "login")
        if frames:
            return streaming(app, client, api)
        runtime = Runtime(app)
        seed = app.send("bot-main", {"text": "seed"}, "seed")
        app.finish_turn(app.store.get("turn", seed["turn_id"]), "ok")
        body = {"text": "next", "work_hint_id": seed["work_id"], "stream_id": "tab"}
        ack, answer, total = [], [], []
        for i, n in enumerate([4] + [1] * 9):
            barrier = threading.Barrier(n)

            def send():
                barrier.wait(timeout=5)
                return post("bots/bot-main/messages", body, f"send-{i}")

            before = len(endpoint.received)
            start = perf_counter()
            with ThreadPoolExecutor(n) as pool:
                futures = [pool.submit(send) for _ in range(n)]
                results = [f.result() for f in futures]
            submitted = perf_counter()
            assert all(r == results[0] for r in results)
            assert results[0]["work_id"] == seed["work_id"]
            calls = len(endpoint.received) - before
            runtime.scheduler.run_one_sync()
            finished = perf_counter()
            assert len(endpoint.received) - before - calls == 1
            assert app.store.get("turn", results[0]["turn_id"])["status"] == "done"
            if n > 1:
                print(f"{n} concurrent sends, {calls} routing requests, 1 answer request", flush=True)
            else:
                assert calls == 1
                ack.append(submitted - start)
                answer.append(finished - submitted)
                total.append(finished - start)
        report("ordinary HTTP follow-up through acknowledgement", ack)
        report("scheduler through durable answer", answer)
        report("ordinary follow-up through durable answer", total)


if __name__ == "__main__":
    os.environ.pop("TYPESAFE_API_KEY", None)
    print("SQLite", sqlite3.sqlite_version)
    loopback()
    loopback(frames=True)
    for size in (20, 500, 1500, 3000):
        history(size)
