"""The first-run secret contract and the frozen product entry: a frozen build
must reuse launch.py's single first-run logic (interactive generate-once / non-interactive
fail-closed) and dispatch in-process, not bypass it by importing pangpang.__main__ directly."""
import argparse
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import launch
from pangpang import cli
from pangpang.vault import Vault


class FirstRunTokenContractTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ)
        self.env.start()
        os.environ.pop("PANGPANG_TOKEN", None)
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()
        self.env.stop()

    def test_existing_env_token_wins_without_touching_vault(self):
        os.environ["PANGPANG_TOKEN"] = "x" * 30
        with patch("pangpang.vault.secure_directory", return_value=self.data) as secure, \
             patch("pangpang.vault.Vault") as V:
            self.assertEqual(launch.resolve_access_token(self.data, False, argparse.ArgumentParser()), "x" * 30)
        secure.assert_called_once_with(self.data)
        V.assert_not_called()

    @unittest.skipIf(os.name == "nt", "symlink creation may require Windows privilege")
    def test_data_root_symlink_is_rejected_before_token_or_vault_use(self):
        target = self.data / "real-data"
        target.mkdir()
        alias = self.data / "alias-data"
        alias.symlink_to(target, target_is_directory=True)
        os.environ["PANGPANG_TOKEN"] = "x" * 30
        with patch("pangpang.vault.Vault") as V:
            with self.assertRaisesRegex(RuntimeError, "unsafe_data_directory"):
                launch.resolve_access_token(alias, False, argparse.ArgumentParser())
        V.assert_not_called()

    def test_noninteractive_first_run_fails_closed(self):
        # No token, no tty -> must error, never silently provision a secret.
        with patch.object(sys.stdout, "isatty", return_value=False):
            with self.assertRaises(SystemExit):
                launch.resolve_access_token(self.data, False, argparse.ArgumentParser())
        # And nothing was persisted.
        v = Vault(self.data / "vault")
        try:
            self.assertFalse(v.has("web-access-token"))
        finally:
            v.close()

    def test_interactive_first_run_generates_once_and_persists(self):
        with patch.object(sys.stdout, "isatty", return_value=True):
            token = launch.resolve_access_token(self.data, False, argparse.ArgumentParser())
        self.assertGreaterEqual(len(token), 24)
        # Second call returns the SAME persisted token (generate-once).
        os.environ.pop("PANGPANG_TOKEN", None)
        with patch.object(sys.stdout, "isatty", return_value=True):
            again = launch.resolve_access_token(self.data, False, argparse.ArgumentParser())
        self.assertEqual(token, again)


class ReadOnlyAccessKeyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "data"
        self.args = ["cloud", "--show-access-key", "--data", str(self.data)]
        self.enterContext(patch.dict(os.environ))
        for name in ("PANGPANG_TOKEN", "XIAN_PANGPANG_TOKEN"):
            os.environ.pop(name, None)
        self.enterContext(patch("pangpang.cli.source_root", return_value=self.root))
        self.enterContext(contextlib.chdir(Path.cwd()))
        for target in ("pangpang.cli.resolve_access_token", "pangpang.product_runtime.prepare_product",
                       "pangpang.cli.dispatch", "pangpang.cli.ensure_model_runtime", "pangpang.cli.subprocess.call"):
            self.enterContext(patch(target, side_effect=AssertionError("entered startup")))

    def run_cli(self, entry=cli.main, *, tty=True, success=True):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
             patch.object(sys.stdin, "isatty", return_value=tty), patch.object(out, "isatty", return_value=tty):
            if success:
                self.assertEqual(entry(self.args), 0)
            else:
                with self.assertRaises(SystemExit):
                    entry(self.args)
        return out.getvalue()

    def test_installed_source_and_frozen_entry_read_without_starting_or_mutating(self):
        self.data.mkdir(mode=0o700)
        db = Vault(self.data / "vault")
        self.addCleanup(db.close)
        db.set("web-access-token", "a" * 32)
        (self.data / "coordinator.lock").write_text("busy")
        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.data.rglob("*") if p.is_file()}
        before = snapshot()
        with patch.object(Vault, "__init__", side_effect=AssertionError("writable open")):
            for frozen in (True, False):
                with patch.object(sys, "frozen", frozen, create=True):
                    self.assertIn("a" * 32, self.run_cli(launch.main))
            self.assertIn("a" * 32, self.run_cli())
            self.assertNotIn("a" * 32, self.run_cli(tty=False, success=False))
        self.assertEqual(before, snapshot())

    def test_relative_data_follows_cloud_startup_in_checkout_and_wheel(self):
        caller = self.root / "caller"
        caller.mkdir()
        for base, marker in ((self.root, "x"), (caller, "y")):
            data = base / "data"
            data.mkdir(mode=0o700)
            vault = Vault(data / "vault")
            vault.set("web-access-token", marker * 32)
            vault.close()
        self.args[-1] = "data"
        for source, expected in ((False, "y"), (True, "x")):
            with contextlib.chdir(caller), patch("pangpang.layout.is_source_checkout", return_value=source):
                result = self.run_cli()
                self.assertIn(expected * 32, result)
                self.assertNotIn(("y" if source else "x") * 32, result)

    def test_missing_key_or_directory_never_provisions(self):
        self.run_cli(success=False)
        self.assertFalse(self.data.exists())
        self.data.mkdir(mode=0o700)
        db = Vault(self.data / "vault")
        self.addCleanup(db.close)
        self.run_cli(success=False)
        self.assertFalse(db.has("web-access-token"))

    def test_env_source_is_named_but_not_printed(self):
        os.environ["PANGPANG_TOKEN"] = "b" * 32
        result = self.run_cli()
        self.assertIn("PANGPANG_TOKEN", result)
        self.assertNotIn("b" * 32, result)
        self.assertFalse(self.data.exists())
        self.args[0] = "connector"
        self.run_cli(success=False)

    @unittest.skipIf(os.name == "nt", "symlink creation may require Windows privilege")
    def test_unsafe_links_and_permissions_are_refused_without_repair(self):
        self.data.mkdir(mode=0o700)
        db = Vault(self.data / "vault")
        db.set("web-access-token", "c" * 32)
        db.close()
        key = self.data / "vault" / "master.key"
        key.chmod(0o644)
        self.assertNotIn("c" * 32, self.run_cli(success=False))
        self.assertEqual(key.stat().st_mode & 0o777, 0o644)
        key.chmod(0o600)
        key.rename(self.root / "real")
        key.symlink_to(self.root / "real")
        self.assertNotIn("c" * 32, self.run_cli(success=False))


class FrozenEntryTests(unittest.TestCase):
    def test_frozen_cloud_runs_token_contract_then_dispatches_in_process(self):
        # The frozen entry must run the first-run token contract (so a clean user never needs
        # to know PANGPANG_TOKEN) and then call pangpang.__main__.main in-process -- not
        # re-exec a system interpreter, and not bypass launch's first-run logic.
        args = argparse.Namespace(role="cloud", data=None, show_access_key=False)
        with patch("pangpang.pi_worker_command.packaged_worker_command", return_value=["bun"]), \
             patch("pangpang.cli.resolve_access_token", return_value="t" * 30) as tok, \
             patch("pangpang.__main__.main", return_value=0) as role_main:
            rc = launch.run_frozen(args, ["--port", "8790"], argparse.ArgumentParser())
        self.assertEqual(rc, 0)
        tok.assert_called_once()
        role_main.assert_called_once()
        self.assertEqual(os.environ["PANGPANG_TOKEN"], "t" * 30)
        from pangpang.cli import source_root
        self.assertEqual(sys.argv, ["pangpang", "--data", str((source_root() / "data-v2").absolute()), "--port", "8790"])

    def test_frozen_cloud_fails_closed_on_corrupt_release_bundle_never_node(self):
        # A missing/corrupt release bun must fail startup, not defer to first exchange and
        # never fall through to Node. packaged_worker_command raises -> parser.error (SystemExit).
        args = argparse.Namespace(role="cloud", data=None, show_access_key=False)
        with patch("pangpang.pi_worker_command.packaged_worker_command",
                   side_effect=ValueError("pi_worker_incomplete_release_bundle")), \
             patch("pangpang.cli.resolve_access_token") as tok, \
             patch("pangpang.__main__.main") as role_main:
            with self.assertRaises(SystemExit):
                launch.run_frozen(args, [], argparse.ArgumentParser())
        tok.assert_not_called() # never reached the token contract
        role_main.assert_not_called() # never started the coordinator, never Node

    def test_frozen_cloud_absent_release_dir_fails_closed_via_real_resolver(self):
        # Same red line but through the REAL resolver (no stub): sys.frozen=True + an absent
        # runtime/pi-worker directory must fail startup, not return None and start anyway.
        import pangpang.pi_worker_command as pwc
        args = argparse.Namespace(role="cloud", data=None, show_access_key=False)
        with patch("pangpang.pi_worker_command.release_root", return_value=Path(tempfile.gettempdir()) / "xpp-absent-release"), \
             patch.object(pwc.sys, "frozen", True, create=True), \
             patch("pangpang.cli.resolve_access_token") as tok, \
             patch("pangpang.__main__.main") as role_main:
            with self.assertRaises(SystemExit):
                launch.run_frozen(args, [], argparse.ArgumentParser())
        tok.assert_not_called()
        role_main.assert_not_called()

    def test_frozen_connector_does_not_require_token(self):
        args = argparse.Namespace(role="connector", data=None, show_access_key=False)
        with patch("pangpang.cli.resolve_access_token") as tok, \
             patch("pangpang.connector.main", return_value=0) as role_main:
            rc = launch.run_frozen(args, [], argparse.ArgumentParser())
        self.assertEqual(rc, 0)
        tok.assert_not_called() # connector has no web token contract
        role_main.assert_called_once()


class LaunchPrereqHintTests(unittest.TestCase):
    """Version errors name a fix. They never run the printed command."""

    def test_old_python_error_names_platform_fixes(self):
        cwd = os.getcwd()
        err = io.StringIO()
        try:
            with patch("sys.argv", ["launch.py", "cloud"]), \
                    patch.object(sys, "version_info", (3, 10, 0)), \
                    contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as caught:
                    launch.main()
        finally:
            os.chdir(cwd)
        self.assertEqual(caught.exception.code, 2)
        text = err.getvalue()
        self.assertIn("Python 3.11+ required", text)
        self.assertIn("brew install python@3.13", text)
        self.assertIn("apt install python3 python3-venv", text)
        self.assertIn("winget install -e --id Python.Python.3.13", text)

    def test_old_node_error_names_platform_fixes(self):
        root = Path(launch.__file__).resolve().parent
        err = io.StringIO()
        with patch("pangpang.pi_worker_command.packaged_worker_command", return_value=None), \
                patch("pangpang.cli.subprocess.check_output", return_value="v20.18.0\n"), \
                contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as caught:
                launch.ensure_model_runtime(root, root / ".venv", argparse.ArgumentParser())
        self.assertEqual(caught.exception.code, 2)
        text = err.getvalue()
        self.assertIn("Node.js >=22.19", text)
        self.assertIn("brew install node@22", text)
        self.assertIn("apt install nodejs npm", text)
        self.assertIn("NodeSource", text)
        self.assertIn("winget install -e --id OpenJS.NodeJS.22", text)
        self.assertNotIn("curl", text.lower())


if __name__ == "__main__":
    unittest.main()
