"""Explicit catalog scan for a host-local machine that already has Pi."""
import copy
import json
import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pangpang.execution import ADAPTER_CATALOG
from pangpang.onboarding import empty_config
from pangpang.service import Service
from pangpang.store import Fault


def _script(path):
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


class LocalBuiltinScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.data = self.root / "data"
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        self.claude = self.bin_dir / "claude"
        self.codex = self.bin_dir / "codex"
        cfg = empty_config()
        cfg["hosts"] = [{"id": "host-local", "name": "this-machine", "transport": "local",
                         "os": "Linux", "allowed_roots": [str(self.workspace)]}]
        self.app = Service(cfg, self.data)
        original_which = shutil.which

        def only_absolute(name):
            return original_which(name) if os.path.isabs(str(name)) else None

        with patch("pangpang.service.shutil.which", side_effect=only_absolute):
            self.app.ensure_local_host(str(self.workspace), discover=True)
        self.assertIn("inst-local-pi", self.app.execution.installations)
        candidate = copy.deepcopy(self.app.config)
        pi = next(row for row in candidate["installations"] if row["id"] == "inst-local-pi")
        pi["env"] = {"CLAUDE_CONFIG_DIR": "/keep-pi"}
        pi["extra_argv"] = ["--keep-pi"]
        self.app.commit_managed_config(candidate)
        self.app.store.put("probe", {"id": "inst-local-pi", "available": True,
                                      "version": "pi-test", "policy_digest": "keep-probe"})
        self.app.store.put("setup_request", {"id": "setup-keep", "host_id": "host-local",
                                              "status": "needs_approval",
                                              "proposal": {"action": "configure", "adapter": "gemini"}})
        self._which_on = False

    def tearDown(self):
        self.app.store.close()
        self.tmp.cleanup()

    def _which(self, name):
        if name == "claude" and self._which_on and self.claude.exists():
            return str(self.claude)
        if name == "codex" and self._which_on and self.codex.exists():
            return str(self.codex)
        return None

    def _call(self, fn):
        with patch("pangpang.onboarding.shutil.which", side_effect=self._which):
            return fn()

    def _scan(self):
        with patch("pangpang.onboarding.shutil.which", side_effect=self._which), \
                patch.object(self.app, "probe") as probe, \
                patch("subprocess.run") as run, \
                patch("subprocess.Popen") as popen:
            result = self.app.onboarding.scan_local_builtins()
            again = self.app.onboarding.scan_local_builtins()
        self.assertFalse(probe.called)
        self.assertFalse(run.called)
        self.assertFalse(popen.called)
        self.assertEqual(result, again)
        return result

    def _pi(self):
        return copy.deepcopy(self.app.execution.installations["inst-local-pi"])

    def _preserved(self, before):
        after = self._pi()
        self.assertEqual(after["env"], before["env"])
        self.assertEqual(after["extra_argv"], before["extra_argv"])
        self.assertEqual(after["cwd"], before["cwd"])
        self.assertEqual(after["argv"], before["argv"])
        probe = self.app.store.get("probe", "inst-local-pi")
        self.assertEqual(probe["policy_digest"], "keep-probe")
        self.assertEqual(self.app.store.get("setup_request", "setup-keep")["status"], "needs_approval")

    def test_pi_only_then_claude_and_codex_register_only_after_approval(self):
        before = self._pi()
        first = self._scan()
        names = {row["adapter"] for row in first["candidates"]}
        self.assertNotIn("claude-code", names)
        self.assertNotIn("codex", names)
        self._preserved(before)

        _script(self.claude)
        _script(self.codex)
        self._which_on = True
        found = self._scan()
        by_name = {row["adapter"]: row for row in found["candidates"]}
        for adapter, binary, flag in (("claude-code", self.claude, "-p"), ("codex", self.codex, "exec")):
            row = by_name[adapter]
            self.assertEqual(row["binary"], os.path.realpath(binary))
            self.assertEqual(row["argv"][0], os.path.realpath(binary))
            self.assertIn(flag, row["argv"])
            self.assertEqual(row["allowed_roots"], [str(self.workspace)])
            self.assertEqual(row["cwd"], str(self.workspace))
            self.assertFalse(row["registered"])
            self.assertFalse(row["hash_verified"])
            self.assertFalse(row["pinned"])
            self.assertNotIn("sha256", row)
            self.assertNotIn("verified", row)
            self.assertIsNone(row["rejected"])
        self._preserved(before)

        staged = self._call(lambda: self.app.onboarding.stage_local_builtin("claude-code"))
        again = self._call(lambda: self.app.onboarding.stage_local_builtin("claude-code"))
        self.assertEqual(again["request_id"], staged["request_id"])
        self.assertNotIn("claude-code-host-local", self.app.execution.installations)
        with patch("pangpang.onboarding.shutil.which", side_effect=self._which), \
                patch.object(self.app, "probe", return_value={"available": True, "probed": True}):
            approved = self.app.onboarding.approve(staged["request_id"])
        self.assertEqual(approved["installation_id"], "claude-code-host-local")
        created = self.app.execution.installations["claude-code-host-local"]
        self.assertEqual(created["argv"][0], os.path.realpath(self.claude))
        self.assertEqual(created["argv"][1:], ADAPTER_CATALOG["claude-code"]["argv"])
        self.assertEqual(created["cwd"], str(self.workspace))
        self._preserved(before)

        quiet = self._scan()
        claude = next(row for row in quiet["candidates"] if row["adapter"] == "claude-code")
        self.assertTrue(claude["registered"])
        self.assertFalse(claude["binary_changed"])
        self.assertFalse(claude["hash_verified"])
        self.assertEqual(self._call(lambda: self.app.onboarding.stage_local_builtin("claude-code"))["status"], "already_registered")

    def test_binary_change_keeps_the_rest_of_the_installation(self):
        first = self.bin_dir / "claude-a"
        second = self.bin_dir / "claude-next"
        _script(first)
        _script(second)
        self.claude.symlink_to(first)
        self._which_on = True
        before = self._pi()
        staged = self._call(lambda: self.app.onboarding.stage_local_builtin("claude-code"))
        with patch("pangpang.onboarding.shutil.which", side_effect=self._which), \
                patch.object(self.app, "probe", return_value={"available": True, "probed": True}):
            self.app.onboarding.approve(staged["request_id"])
        candidate = copy.deepcopy(self.app.config)
        row = next(item for item in candidate["installations"] if item["id"] == "claude-code-host-local")
        row["extra_argv"] = ["--keep-claude"]
        row["env"] = {"CLAUDE_CONFIG_DIR": "/keep-claude"}
        self.app.commit_managed_config(candidate)
        self.claude.unlink()
        self.claude.symlink_to(second)
        found = self._scan()
        changed = next(item for item in found["candidates"] if item["adapter"] == "claude-code")
        self.assertTrue(changed["binary_changed"])
        self.assertNotEqual(changed["binary"], changed["registered_binary"])
        self.assertEqual(self.app.execution.installations["claude-code-host-local"]["extra_argv"], ["--keep-claude"])
        refreshed = self._call(lambda: self.app.onboarding.stage_local_builtin("claude-code"))
        with patch("pangpang.onboarding.shutil.which", side_effect=self._which), \
                patch.object(self.app, "probe", return_value={"available": True, "probed": True}):
            self.app.onboarding.approve(refreshed["request_id"])
        current = self.app.execution.installations["claude-code-host-local"]
        self.assertEqual(current["argv"][0], os.path.realpath(second))
        self.assertEqual(current["extra_argv"], ["--keep-claude"])
        self.assertEqual(current["env"], {"CLAUDE_CONFIG_DIR": "/keep-claude"})
        self._preserved(before)

    def test_workspace_outside_roots_is_rejected_and_config_stays(self):
        _script(self.codex)
        self._which_on = True
        before = json.dumps(self.app.config, sort_keys=True)
        outside = self.root / "outside"
        outside.mkdir()
        with patch("pangpang.onboarding.shutil.which", side_effect=self._which):
            with self.assertRaises(Fault) as ctx:
                self.app.onboarding.stage_local_builtin("codex", cwd=str(outside))
        self.assertEqual(ctx.exception.code, "cwd_outside_allowed_roots")
        self.assertEqual(json.dumps(self.app.config, sort_keys=True), before)
        self.assertNotIn("codex-host-local", self.app.execution.installations)

    def test_control_only_does_not_scan_or_register(self):
        cfg = copy.deepcopy(self.app.config)
        other = Service(cfg, self.root / "control-data", control_only=True)
        self.addCleanup(other.store.close)
        probe = other.store.put("probe", {"id": "inst-local-pi", "available": True, "policy_digest": "stay"})
        with patch("pangpang.onboarding.shutil.which", side_effect=self._which), \
                patch.object(other, "probe") as probed, \
                patch("subprocess.run") as run:
            result = other.onboarding.scan_local_builtins()
            with self.assertRaises(Fault) as ctx:
                other.onboarding.stage_local_builtin("claude-code")
        self.assertTrue(result["control_only"])
        self.assertEqual(result["candidates"], [])
        self.assertEqual(ctx.exception.code, "control_only_no_local_executor")
        self.assertIn("inst-local-pi", other.execution.installations)
        self.assertEqual(other.store.get("probe", "inst-local-pi")["policy_digest"], probe["policy_digest"])
        self.assertFalse(probed.called)
        self.assertFalse(run.called)


if __name__ == "__main__":
    unittest.main()
