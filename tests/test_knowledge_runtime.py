"""Knowledge bearer credentials stay out of native output and receipts.

The real supervisor runs a local Python app-server fixture, never a model or an
HTTP MCP service. Windows uses its real Job Object; POSIX uses the existing
explicitly consented process-group tier. All credentials below are fake.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pangpang import runner


ENV_NAME = "TEST_PP_KNOWLEDGE_BEARER"
FAKE_TOKEN = "DUMMY_KNOWLEDGE_TOKEN_4f52c784c53b"
APP_SERVER = r'''
import json, os, sys

def emit(value):
    print(json.dumps(value), flush=True)

for line in sys.stdin:
    request = json.loads(line)
    method = request.get("method")
    if method == "initialize":
        emit({"id": request["id"], "result": {"userAgent": "local-fixture"}})
    elif method == "thread/start":
        emit({"id": request["id"], "result": {"thread": {"id": "fixture-thread"}}})
    elif method == "turn/start":
        turn = {"id": "fixture-turn", "status": "inProgress"}
        emit({"id": request["id"], "result": {"turn": turn}})
        emit({"method": "turn/started", "params": {"threadId": "fixture-thread", "turn": turn}})
        secret = os.environ["TEST_PP_KNOWLEDGE_BEARER"]
        print("fixture stderr: " + secret, file=sys.stderr, flush=True)
        emit({"method": "item/completed", "params": {"threadId": "fixture-thread",
              "turnId": "fixture-turn", "item": {"type": "agentMessage",
              "id": "fixture-answer", "phase": "final_answer", "text": "fixture result: " + secret}}})
        emit({"method": "turn/completed", "params": {"threadId": "fixture-thread",
              "turn": {"id": "fixture-turn", "status": "completed"}}})
'''


class KnowledgeRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name).resolve()
        self.workspace = root / "workspace"
        self.workspace.mkdir()
        self.directory = root / "control" / "run"
        self.directory.mkdir(parents=True)
        self.stub = root / "fixture_app_server.py"
        self.stub.write_text(APP_SERVER, encoding="utf-8")
        self.tier = "windows-job-object" if os.name == "nt" else runner.PGROUP_COOPERATIVE
        self.spec = {
            "execution_id": "exec-" + "ab" * 16, "spec_digest": "fixture-spec",
            "attempt_uuid": "fixture-attempt",
            "argv": [sys.executable, str(self.stub), "app-server"],
            "stdin_protocol": runner.CODEX_APP_SERVER,
            "prompt": "Return the local fixture result", "prompt_mode": "stdin",
            "cwd": str(self.workspace), "allowed_roots": [str(self.workspace)],
            "control_roots": [str(root / "control")], "inputs": [], "outputs": [],
            "resources": [], "timeout_s": 10, "supervision_floor": self.tier,
            "allow_pgroup_cooperative": os.name != "nt",
            "env_allowlist": [ENV_NAME],
            "knowledge_connections": [{"id": "fixture-knowledge",
                "url": "https://unused.invalid/mcp", "bearer_token_env": ENV_NAME}],
        }
        # Script launch imports this sibling by its bare name. A package-imported
        # supervisor needs the same module without adding pangpang/ to sys.path
        # (which would shadow the standard-library http package).
        if os.name == "nt":
            from pangpang import windows_job
            modules = patch.dict(sys.modules, {"windows_job": windows_job})
            modules.start()
            self.addCleanup(modules.stop)

    def supervise(self):
        runner.write_json(self.directory / "spec.json", self.spec)
        with patch.object(runner, "_detect_supervision", return_value=self.tier), \
                patch.object(runner, "STREAM_IDLE_CLOSE_S", 0.1):
            runner.supervise(self.directory)
        return runner.inspect(self.directory, include_tail=True)

    def test_environment_bearer_is_redacted_from_native_output_and_lean_probe(self):
        self.spec["lean_enabled"] = True
        original_which = runner.shutil.which
        original_run = subprocess.run

        def which(command, *args, **kwargs):
            return sys.executable if command == "lean" else original_which(command, *args, **kwargs)

        def probe(argv, *args, **kwargs):
            if argv == [sys.executable, "--version"]:
                return subprocess.CompletedProcess(argv, 0, "Lean fixture " + FAKE_TOKEN, "")
            return original_run(argv, *args, **kwargs)

        with patch.dict(os.environ, {ENV_NAME: FAKE_TOKEN}), \
                patch.object(runner.shutil, "which", side_effect=which), \
                patch.object(runner.subprocess, "run", side_effect=probe):
            receipt = self.supervise()

        self.assertEqual(receipt["status"], "succeeded", receipt)
        self.assertTrue(receipt["process_tree_confirmed"])
        self.assertIn("fixture result: [redacted]", receipt["result_text"])
        self.assertIn("[redacted]", receipt["lean"]["toolchain"])
        self.assertEqual(receipt["lean"]["proof_status"], "not_assessed")
        output = (self.directory / "output.log").read_text(encoding="utf-8")
        # stdout/stderr share the bounded log and may interleave between chunks.
        self.assertIn("fixture stderr:", output)
        self.assertGreaterEqual(output.count("[REDACTED]"), 2)
        self.assertNotIn(FAKE_TOKEN, output)
        self.assertNotIn(FAKE_TOKEN, json.dumps(receipt))
        self.assertNotIn(FAKE_TOKEN, (self.directory / "receipt.json").read_text(encoding="utf-8"))
        self.assertNotIn(FAKE_TOKEN, (self.directory / "spec.json").read_text(encoding="utf-8"))

    def test_missing_bearer_refuses_before_starting_any_native_process(self):
        with patch.dict(os.environ):
            os.environ.pop(ENV_NAME, None)
            with patch.object(runner.subprocess, "Popen") as start:
                receipt = self.supervise()
            start.assert_not_called()
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual(receipt["not_launched"], "runner_prelaunch")
        self.assertIn("knowledge_credential_unavailable", receipt["error"])


if __name__ == "__main__":
    unittest.main()
