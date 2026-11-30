"""Executor prose becomes a normal Work reply while the task is still running.

A finished assistant text block is stored as an assistant message. Thinking,
tool calls, tool results, and blank text are not. The message does not wake
a planner turn and is not written into the checkpoint. Already stored lines
remain if the task later fails; an open buffer is not stored.
"""
import json
import os
import signal
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from test_bot_runtime import config
from pangpang import history, runner
from pangpang.connector import Connector
from pangpang.context import _frame
from pangpang.execution import ACP, CLAUDE_STREAM_JSON, CODEX_APP_SERVER
from pangpang.runtime import Runtime
from pangpang.service import Service
from pangpang.store import Fault
from pangpang.vault import Vault


SECRET = "sk-NARRATIONSECRET0123456789abcdef"
THINKING = "THINKING_ONLY"
TOOL = "TOOL_ONLY"
RESULT = "RESULT_ONLY"


def _assistant(text, extra=()):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}, *extra]}}


def _tool(name, command):
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": name, "input": {"command": command}}]}}


class NarrationTests(unittest.TestCase):
    def test_complete_text_is_kept_and_noise_is_not(self):
        hold = runner.Narration()
        hold.feed(CLAUDE_STREAM_JSON, {"type": "assistant", "message": {"content": [
            {"type": "thinking", "thinking": THINKING},
            {"type": "text", "text": "   "},
            {"type": "text", "text": "I am reading the file."}]}})
        hold.feed(CLAUDE_STREAM_JSON, _tool("Bash", TOOL))
        hold.feed(CLAUDE_STREAM_JSON, {"type": "user", "message": {"content": [
            {"type": "tool_result", "content": RESULT}]}})
        hold.feed(CLAUDE_STREAM_JSON, {"type": "assistant", "message": {"content": "   "}})
        hold.feed(CODEX_APP_SERVER, {"method": "item/started", "params": {"item": {
            "type": "agentMessage", "text": "not yet"}}})
        hold.feed(CODEX_APP_SERVER, {"method": "item/completed", "params": {"item": {
            "type": "commandExecution", "command": TOOL}}})
        hold.feed(CODEX_APP_SERVER, {"method": "item/completed", "params": {"item": {
            "type": "agentMessage", "text": "Looking now.", "phase": "commentary"}}})
        ready = hold.take()
        self.assertEqual(ready, ["I am reading the file.", "Looking now."])
        blob = json.dumps(ready)
        for hidden in (THINKING, TOOL, RESULT, "not yet"):
            self.assertNotIn(hidden, blob)

    def test_adjacent_short_blocks_merge_and_a_tool_splits_them(self):
        hold = runner.Narration()
        hold.feed(CLAUDE_STREAM_JSON, _assistant("First."))
        hold.feed(CLAUDE_STREAM_JSON, _assistant("Second."))
        self.assertEqual(hold.take(), ["First.\nSecond."])
        hold.feed(CLAUDE_STREAM_JSON, _assistant("Before."))
        hold.feed(CLAUDE_STREAM_JSON, _tool("Read", "src/a.py"))
        hold.feed(CLAUDE_STREAM_JSON, _assistant("After."))
        self.assertEqual(hold.take(), ["Before.", "After."])

    def test_overlong_text_splits_on_the_chat_byte_cap(self):
        body = "a" * (runner.NARRATION_TEXT_LIMIT + 1)
        parts = runner.split_prose(body)
        self.assertEqual("".join(parts), body)
        self.assertTrue(all(len(part.encode()) <= runner.NARRATION_TEXT_LIMIT for part in parts))
        # A cut must not land in the middle of a character.
        cjk = "你" * 5334
        self.assertGreater(len(cjk.encode()), runner.NARRATION_TEXT_LIMIT)
        joined = "".join(runner.split_prose(cjk))
        self.assertEqual(joined, cjk)
        hold = runner.Narration()
        hold.feed(CLAUDE_STREAM_JSON, _assistant(body))
        self.assertEqual("".join(hold.take()), body)

    def test_acp_paragraph_is_released_and_the_tail_is_not(self):
        hold = runner.Narration()
        hold.feed(ACP, {"method": "session/update", "params": {"update": {
            "sessionUpdate": "agent_thought_chunk",
            "content": {"type": "text", "text": THINKING}}}})
        for piece in ("I finished", " the scan.\n\n", "still going"):
            hold.feed(ACP, {"method": "session/update", "params": {"update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": piece}}}})
        self.assertEqual(hold.take(), ["I finished the scan."])
        self.assertEqual(hold.pending, "still going")
        self.assertEqual(hold.take(), [])

    def test_redactor_removes_a_secret_before_the_line_is_stored(self):
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(directory, ignore_errors=True))
        hold = runner.Narration()
        hold.feed(CLAUDE_STREAM_JSON, _assistant("token " + SECRET))
        seq = [0]
        runner.publish_executor_prose(directory, hold, [SECRET], seq)
        rows = runner.read_narration(directory)
        self.assertEqual([row["text"] for row in rows], ["token [REDACTED]"])
        raw = (directory / runner.NARRATION_FILE).read_text(encoding="utf-8")
        self.assertNotIn(SECRET, raw)
        # An open paragraph is not published.
        hold.feed(ACP, {"method": "session/update", "params": {"update": {
            "sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": "partial " + SECRET}}}})
        runner.publish_executor_prose(directory, hold, [SECRET], seq)
        self.assertEqual(len(runner.read_narration(directory)), 1)
        self.assertNotIn(SECRET, (directory / runner.NARRATION_FILE).read_text(encoding="utf-8"))

    def test_a_secret_that_crosses_the_chat_byte_cap_is_redacted(self):
        # The chat cap sits inside the secret when this prefix is 15990 bytes.
        body = ("A" * 15990) + SECRET + " END"
        parts = runner.split_prose(body)
        self.assertGreater(len(parts), 1)
        self.assertFalse(any(SECRET in part for part in parts))
        # Redacting each cut piece in isolation leaves the split secret intact.
        self.assertIn(SECRET, "".join(runner.redact_prose(part, [SECRET]) for part in parts))
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(directory, ignore_errors=True))
        hold = runner.Narration()
        hold.feed(CLAUDE_STREAM_JSON, _assistant(body))
        runner.publish_executor_prose(directory, hold, [SECRET], [0])
        rows = runner.read_narration(directory)
        self.assertTrue(rows)
        raw = (directory / runner.NARRATION_FILE).read_text(encoding="utf-8")
        self.assertNotIn(SECRET, raw)
        self.assertTrue(any("[REDACTED]" in row["text"] for row in rows))
        self.assertNotIn(SECRET, "".join(row["text"] for row in rows))


def _work(app, key):
    """A Work plus a running task row. Routing is not under test here."""
    sent = app.send("bot-main", {"text": "看一下进度", "allow_write": True}, key)
    execution_id = "exec-" + (key.encode().hex() + "ab" * 16)[:32]
    cwd = app.execution.installations["codex-local"]["cwd"]
    task = app.store.put("task", {
        "id": "task-" + execution_id[-12:],
        "execution_id": execution_id,
        "host_id": "local",
        "installation_id": "codex-local",
        "work_id": sent["work_id"],
        "owner_bot_id": "bot-main",
        "status": "running",
        "spec_digest": "digest",
        "prompt": "read the notes",
        "inputs": [],
        "cwd": cwd,
    })
    return sent, task


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "workspace"
        self.root.mkdir()
        self.app = Service(config(self.root), self.root.parent / "data")
        self.sent, self.task = _work(self.app, "narration")

    def tearDown(self):
        self.app.store.close()
        self.tmp.cleanup()

    def _turns(self):
        return [row["id"] for row in self.app.store.find("turn", work_id=self.sent["work_id"])]

    def test_local_reply_is_a_normal_message_and_not_evidence(self):
        host = self.app.execution.hosts["local"]
        directory = Path(self.app.execution.directory(host, self.task["execution_id"]))
        directory.mkdir(parents=True)
        runner.append_narration(directory, 1, "I am reading the file.")
        runner.append_narration(directory, 2, "The notes mention a deadline.")
        work_before = self.app.store.get("work", self.sent["work_id"])
        turns = self._turns()
        self.assertTrue(self.app.deliver_executor_narration(self.task))
        self.assertFalse(self.app.deliver_executor_narration(self.task))
        messages = [row for row in self.app.store.find("message", bot_id="bot-main")
                    if row.get("executor") is True]
        self.assertEqual([row["content"] for row in messages],
                         ["I am reading the file.", "The notes mention a deadline."])
        for row in messages:
            self.assertEqual(row["kind"], "assistant")
            self.assertEqual(row["from"], "bot-main")
            self.assertEqual(row["work_id"], self.sent["work_id"])
            self.assertFalse(row["inbox_eligible"])
            self.assertEqual(row["wake_intent"], "none")
            self.assertNotIn("turn_id", row)
            frame = _frame(row, self.sent["work_id"])
            self.assertEqual(frame["source"], "executor")
            self.assertEqual(frame["content"], row["content"])
            self.assertNotIn("evidence_ref", frame)
            self.assertNotIn("authority", frame)
        self.assertEqual(self.app.store.get("work", self.sent["work_id"]), work_before)
        self.assertNotIn(messages[0]["id"], (work_before.get("checkpoint") or {}).get("evidence_refs") or [])
        self.assertEqual(self._turns(), turns)
        events = self.app.store.events(0)
        stored = {row["id"] for row in messages}
        self.assertTrue(stored <= {row["entity_id"] for row in events if row["type"] == "message.changed"})
        view = Runtime(self.app, model=object()).invoke(
            self.app.store.get("turn", turns[0]), "read_work", {"work_id": self.sent["work_id"]})
        shown = [row for row in view["messages"] if row.get("executor") is True]
        self.assertEqual(sorted(row["content"] for row in shown),
                         sorted(row["content"] for row in messages))
        self.assertTrue(all("evidence_ref" not in row for row in shown))
        # A later failure does not remove the replies already stored.
        current = self.app.store.get("task", self.task["id"])
        current["status"] = "failed"
        self.app.store.put("task", current)
        self.assertEqual(
            [self.app.store.get("message", row["id"])["content"] for row in messages],
            [row["content"] for row in messages])

    def test_reconcile_delivers_without_settling_the_task(self):
        host = self.app.execution.hosts["local"]
        directory = Path(self.app.execution.directory(host, self.task["execution_id"]))
        directory.mkdir(parents=True)
        runner.append_narration(directory, 1, "Still working.")
        current = self.app.store.get("task", self.task["id"])
        current["status"] = "running"
        self.app.store.put("task", current)
        turns = self._turns()
        with patch.object(self.app.execution, "poll", return_value={"status": "running"}), \
                patch.object(self.app, "_apply_observation", return_value=False):
            self.assertTrue(self.app._reconcile_active_task(current))
        messages = [row for row in self.app.store.find("message", work_id=self.sent["work_id"])
                    if row.get("executor") is True]
        self.assertEqual([row["content"] for row in messages], ["Still working."])
        self.assertEqual(self._turns(), turns)
        self.assertEqual(self.app.store.get("task", self.task["id"])["status"], "running")

    def test_a_long_line_is_split_into_chat_sized_replies(self):
        body = "b" * (runner.NARRATION_TEXT_LIMIT + 5)
        self.assertTrue(self.app.commit_executor_narration(self.task, [{"seq": 1, "text": body}]))
        messages = [row for row in self.app.store.find("message", work_id=self.sent["work_id"])
                    if row.get("executor") is True]
        self.assertEqual("".join(row["content"] for row in messages), body)
        self.assertGreater(len(messages), 1)
        self.assertTrue(all(len(row["content"].encode()) <= runner.NARRATION_TEXT_LIMIT for row in messages))
        self.assertFalse(self.app.commit_executor_narration(self.task, [{"seq": 1, "text": body}]))

    def test_history_and_evidence_reject_executor_prose(self):
        marker = "unique-narration-deadline-token"
        self.assertTrue(self.app.commit_executor_narration(
            self.task, [{"seq": 1, "text": "The notes mention a " + marker + "."}]))
        messages = [row for row in self.app.store.find("message", work_id=self.sent["work_id"])
                    if row.get("executor") is True]
        self.assertEqual(len(messages), 1)
        mid = messages[0]["id"]
        # Chat and sourced continuity still carry the text.
        frame = _frame(messages[0], self.sent["work_id"])
        self.assertIn(marker, frame["content"])
        self.assertNotIn("evidence_ref", frame)
        excerpt = history.excerpt(messages[0])
        self.assertIn(marker, excerpt["excerpt"])
        self.assertTrue(excerpt.get("executor"))
        self.assertNotIn("evidence_ref", excerpt)
        hits = history.search(self.app.store, "bot-main", marker,
                              work_id=self.sent["work_id"])["hits"]
        self.assertNotIn(mid, [row.get("evidence_ref") for row in hits])
        self.assertFalse(hits)
        with self.assertRaises(Fault) as raised:
            self.app.read_evidence("bot-main", mid, self.app.store.get("work", self.sent["work_id"]))
        self.assertEqual(raised.exception.code, "evidence_forbidden")
        with self.assertRaises(Fault) as raised:
            self.app.checkpoint_work("bot-main", self.sent["work_id"], {"evidence_refs": [mid]})
        self.assertEqual(raised.exception.code, "evidence_forbidden")
        work = self.app.store.get("work", self.sent["work_id"])
        self.assertNotIn(mid, (work.get("checkpoint") or {}).get("evidence_refs") or [])


class ConnectorNarrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve() / "workspace"
        self.root.mkdir()
        cloud = config(self.root)
        cloud["hosts"][0].update(transport="connector", credential_env="TEST_DEVICE_KEY")
        self.app = Service(cloud, self.root.parent / "cloud")
        self.sent, self.task = _work(self.app, "connector-narration")
        self.instance = "device-" + "ab" * 16

    def tearDown(self):
        self.app.store.close()
        self.tmp.cleanup()

    def test_sync_stores_the_same_reply_the_web_reads(self):
        work_before = self.app.store.get("work", self.sent["work_id"])
        turns = [row["id"] for row in self.app.store.find("turn", work_id=self.sent["work_id"])]
        text = "I am reading the file."
        body = {"instance_id": self.instance, "reports": [], "receipts": [],
                "narrations": [
                    {"execution_id": self.task["execution_id"], "seq": 1, "text": text},
                    {"execution_id": self.task["execution_id"], "seq": 2, "text": "   "},
                    {"execution_id": "exec-" + "0" * 32, "seq": 1, "text": "other host"},
                ]}
        self.app.broker.sync("local", body)
        self.app.broker.sync("local", body)
        messages = [row for row in self.app.store.find("message", bot_id="bot-main")
                    if row.get("executor") is True]
        self.assertEqual([row["content"] for row in messages], [text])
        self.assertEqual(messages[0]["kind"], "assistant")
        self.assertEqual(messages[0]["from"], "bot-main")
        self.assertFalse(messages[0]["inbox_eligible"])
        self.assertEqual(self.app.store.get("work", self.sent["work_id"]), work_before)
        self.assertEqual(
            [row["id"] for row in self.app.store.find("turn", work_id=self.sent["work_id"])], turns)
        self.assertNotIn(SECRET, messages[0]["content"])


CLAUDE_STUB = r"""
import json, os, sys, time
sys.stdin.readline()
secret = os.environ.get("LEAK_KEY", "")
def emit(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()
emit({"type": "assistant", "message": {"content": [
    {"type": "thinking", "thinking": %r},
    {"type": "text", "text": "token " + secret}]}})
emit({"type": "assistant", "message": {"content": [
    {"type": "tool_use", "name": "Bash", "input": {"command": %r}}]}})
emit({"type": "user", "message": {"content": [
    {"type": "tool_result", "content": %r}]}})
emit({"type": "assistant", "message": {"content": "   "}})
emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "First."}]}})
emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "Second."}]}})
emit({"type": "result", "subtype": "success", "result": "done", "is_error": False})
""" % (THINKING, TOOL, RESULT)


ACP_STUB = r"""
import json, sys
def emit(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()
while True:
    line = sys.stdin.readline()
    if not line:
        break
    msg = json.loads(line)
    method = msg.get("method")
    if method == "initialize" and "id" in msg:
        emit({"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": 1}})
    elif method == "session/new" and "id" in msg:
        emit({"jsonrpc": "2.0", "id": msg["id"], "result": {"sessionId": "sess-stub"}})
    elif method == "session/prompt" and "id" in msg:
        for text in ("I finished", " the scan.\n\n", "still going"):
            emit({"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": text}}}})
        emit({"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
            "sessionUpdate": "agent_thought_chunk",
            "content": {"type": "text", "text": %r}}}})
        emit({"jsonrpc": "2.0", "id": msg["id"], "result": {"stopReason": "end_turn"}})
        break
""" % THINKING


HOLD_STUB = r"""
import json, sys, time
sys.stdin.readline()
sys.stdout.write(json.dumps({"type": "assistant", "message": {"content": [
    {"type": "text", "text": "I am reading the file."}]}}) + "\n")
sys.stdout.flush()
time.sleep(30)
"""


def _supervise(directory):
    with patch.object(runner, "_detect_supervision", return_value=runner.PGROUP_COOPERATIVE):
        runner.supervise(directory)


@unittest.skipUnless(os.name == "posix", "process-group supervise is POSIX")
class StreamTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "workspace"
        self.root.mkdir()
        self.data = self.root.parent / "data"
        self.app = Service(config(self.root), self.data)
        self.sent, self.task = _work(self.app, "stream")
        self.threads = []
        added = "vault" not in sys.modules
        sys.modules["vault"] = sys.modules["pangpang.vault"]
        self._vault_added = added

    def tearDown(self):
        for thread, directory in self.threads:
            if thread.is_alive():
                started = runner.read_json_bounded(directory / "started.json") or {}
                pid = started.get("pid")
                if isinstance(pid, int) and pid > 0:
                    try:
                        os.killpg(pid, signal.SIGKILL)
                    except OSError:
                        pass
                thread.join(5)
        if self._vault_added:
            sys.modules.pop("vault", None)
        self.app.store.close()
        self.tmp.cleanup()

    def _spec(self, stub, *, protocol):
        host = self.app.execution.hosts["local"]
        spec = self.app.execution.spec(self.task)
        spec["argv"] = [sys.executable, stub]
        spec["prompt_mode"] = "stdin"
        spec["timeout_s"] = 20
        spec["supervision_floor"] = runner.PGROUP_COOPERATIVE
        spec["allow_pgroup_cooperative"] = True
        spec.pop("stdin_protocol", None)
        spec.pop("session_protocol", None)
        if protocol == ACP:
            spec["session_protocol"] = ACP
        else:
            spec["stdin_protocol"] = protocol
        directory = Path(self.app.execution.directory(host, self.task["execution_id"]))
        self.app.execution.prepare(host, str(directory), spec)
        return directory

    def _start(self, directory):
        thread = threading.Thread(target=_supervise, args=(directory,))
        self.threads.append((thread, directory))
        thread.start()
        return thread

    def test_claude_stream_reaches_the_chat_without_the_secret(self):
        vault = Vault(self.data / "vault")
        try:
            vault.set("ref-key", SECRET)
        finally:
            vault.close()
        stub = self.root.parent / "claude_stub.py"
        stub.write_text(CLAUDE_STUB, encoding="utf-8")
        directory = self._spec(str(stub), protocol=CLAUDE_STREAM_JSON)
        spec = json.loads((directory / "spec.json").read_text(encoding="utf-8"))
        spec["secret_refs"] = {"LEAK_KEY": "ref-key"}
        spec["vault_path"] = str(self.data / "vault")
        (directory / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
        work_before = self.app.store.get("work", self.sent["work_id"])
        turns = [row["id"] for row in self.app.store.find("turn", work_id=self.sent["work_id"])]
        thread = self._start(directory)
        thread.join(20)
        self.assertFalse(thread.is_alive())
        rows = runner.read_narration(directory)
        blob = "\n".join(row["text"] for row in rows)
        self.assertIn("token [REDACTED]", blob)
        self.assertIn("First.", blob)
        self.assertIn("Second.", blob)
        for hidden in (SECRET, THINKING, TOOL, RESULT):
            self.assertNotIn(hidden, blob)
        log = (directory / "output.log").read_text(encoding="utf-8")
        self.assertNotIn(SECRET, log)
        self.assertIn("[REDACTED]", log)
        self.assertTrue(self.app.deliver_executor_narration(self.task))
        messages = [row for row in self.app.store.find("message", bot_id="bot-main")
                    if row.get("executor") is True]
        joined = "\n".join(row["content"] for row in messages)
        self.assertIn("token [REDACTED]", joined)
        self.assertIn("First.", joined)
        self.assertNotIn(SECRET, joined)
        self.assertTrue(all(row["kind"] == "assistant" and row["from"] == "bot-main" for row in messages))
        self.assertEqual(self.app.store.get("work", self.sent["work_id"]), work_before)
        self.assertEqual(
            [row["id"] for row in self.app.store.find("turn", work_id=self.sent["work_id"])], turns)

    def test_acp_paragraph_is_delivered_and_the_tail_is_dropped(self):
        stub = self.root.parent / "acp_stub.py"
        stub.write_text(ACP_STUB, encoding="utf-8")
        directory = self._spec(str(stub), protocol=ACP)
        thread = self._start(directory)
        thread.join(20)
        self.assertFalse(thread.is_alive())
        rows = runner.read_narration(directory)
        self.assertEqual([row["text"] for row in rows], ["I finished the scan."])
        self.assertNotIn(THINKING, (directory / runner.NARRATION_FILE).read_text(encoding="utf-8"))
        self.assertNotIn("still going", (directory / runner.NARRATION_FILE).read_text(encoding="utf-8"))
        self.app.deliver_executor_narration(self.task)
        messages = [row for row in self.app.store.find("message", work_id=self.sent["work_id"])
                    if row.get("executor") is True]
        self.assertEqual([row["content"] for row in messages], ["I finished the scan."])

    def test_a_killed_run_keeps_the_line_already_written(self):
        stub = self.root.parent / "hold_stub.py"
        stub.write_text(HOLD_STUB, encoding="utf-8")
        directory = self._spec(str(stub), protocol=CLAUDE_STREAM_JSON)
        thread = self._start(directory)
        deadline = time.time() + 10
        while time.time() < deadline:
            rows = runner.read_narration(directory)
            if rows:
                break
            time.sleep(0.05)
        else:
            self.fail("narration was not written")
        started = runner.read_json_bounded(directory / "started.json") or {}
        os.killpg(started["pid"], signal.SIGKILL)
        thread.join(15)
        self.assertFalse(thread.is_alive())
        self.assertEqual([row["text"] for row in runner.read_narration(directory)],
                         ["I am reading the file."])
        self.app.deliver_executor_narration(self.task)
        messages = [row for row in self.app.store.find("message", work_id=self.sent["work_id"])
                    if row.get("executor") is True]
        self.assertEqual([row["content"] for row in messages], ["I am reading the file."])


class ConnectorReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve() / "workspace"
        self.root.mkdir()
        local = config(self.root)
        local.update(host_id="local", cloud_url="http://127.0.0.1:1", credential_env="TEST_DEVICE_KEY")
        self.connector = Connector(local, self.root.parent / "device")

    def tearDown(self):
        self.connector.close()
        self.tmp.cleanup()

    def test_sync_body_carries_new_prose_and_not_the_activity_channel(self):
        execution_id = "exec-" + "cd" * 16
        task = {"execution_id": execution_id, "cwd": str(self.root), "status": "running",
                "host_id": self.connector.host_id}
        self.connector.store.put("local_run", {
            "id": execution_id, "task": task, "status": "active", "created": 1})
        host = self.connector.execution.hosts[self.connector.host_id]
        directory = Path(self.connector.execution.directory(host, execution_id))
        directory.mkdir(parents=True)
        runner.append_narration(directory, 1, "I am reading the file.")
        (directory / "output.log").write_text(json.dumps(
            {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "Read", "input": {"file_path": "src/a.py"}}]}}) + "\n",
            encoding="utf-8")
        bodies = []

        def capture(body):
            bodies.append(body)
            return {"commands": [], "ack": [], "receipt_ack": []}

        self.connector.request = capture
        self.connector.tick()
        self.connector.tick()
        self.assertEqual(bodies[0]["narrations"], [{
            "execution_id": execution_id, "seq": 1, "text": "I am reading the file."}])
        self.assertEqual(bodies[1]["narrations"], [])
        activity = bodies[0]["activities"]
        self.assertTrue(activity)
        self.assertNotIn("I am reading the file.", json.dumps(activity))

    def test_receipt_ack_still_delivers_prose_past_the_batch_cap(self):
        execution_id = "exec-" + "ef" * 16
        task = {"execution_id": execution_id, "cwd": str(self.root), "status": "succeeded",
                "host_id": self.connector.host_id}
        self.connector.store.put("local_run", {
            "id": execution_id, "task": task, "status": "report",
            "receipt": {"execution_id": execution_id, "status": "succeeded"}, "created": 1})
        host = self.connector.execution.hosts[self.connector.host_id]
        directory = Path(self.connector.execution.directory(host, execution_id))
        directory.mkdir(parents=True)
        lines = ["Closed paragraph %d." % (i + 1) for i in range(runner.NARRATION_REPORT_LIMIT + 1)]
        for seq, line in enumerate(lines, start=1):
            self.assertTrue(runner.append_narration(directory, seq, line))
        bodies = []

        def capture(body):
            bodies.append(body)
            return {"commands": [], "ack": [], "receipt_ack": [execution_id]}

        self.connector.request = capture
        self.connector.tick()
        self.assertEqual(len(bodies[0]["narrations"]), runner.NARRATION_REPORT_LIMIT)
        self.assertEqual([row["seq"] for row in bodies[0]["narrations"]],
                         list(range(1, runner.NARRATION_REPORT_LIMIT + 1)))
        self.assertIn({"execution_id": execution_id, "status": "succeeded"},
                      bodies[0]["receipts"])
        run = self.connector.store.get("local_run", execution_id)
        self.assertEqual(run["status"], "acknowledged")
        self.assertTrue(run.get("narration_pending"))

        # A restarted connector resumes after the persisted cursor, delivers
        # the remaining line, and does not upload the already-accepted ones.
        data = self.connector.data
        config = self.connector.config
        self.connector.close()
        restarted = Connector(config, data)
        self.addCleanup(restarted.close)
        replay = []

        def capture_again(body):
            replay.append(body)
            return {"commands": [], "ack": [], "receipt_ack": [execution_id]}

        restarted.request = capture_again
        restarted.tick()
        self.assertEqual([row["text"] for row in replay[0]["narrations"]], [lines[-1]])
        self.assertEqual(replay[0]["narrations"][0]["seq"], runner.NARRATION_REPORT_LIMIT + 1)
        run = restarted.store.get("local_run", execution_id)
        self.assertEqual(run["status"], "acknowledged")
        self.assertFalse(run.get("narration_pending"))
        restarted.tick()
        self.assertEqual(replay[1]["narrations"], [])
        delivered = [row["text"] for row in bodies[0]["narrations"] + replay[0]["narrations"]]
        self.assertEqual(delivered, lines)
