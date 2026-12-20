"""A chat upload on the coordinator can be read by an executor on another device."""
import base64
import hashlib
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

from test_bot_runtime import config, call
from pangpang import runner
from pangpang.planner_prompt import PLANNER_SYSTEM
from pangpang.runtime import Runtime
from pangpang.service import Service, portable_upload
from pangpang.store import Fault, assert_no_txn_io


def b64(raw):
    return base64.b64encode(raw).decode()


class UploadDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.local_root = base / "local-ws"
        self.device_root = base / "device-ws"
        self.local_root.mkdir()
        self.device_root.mkdir()
        cfg = config(self.local_root)
        cfg["hosts"].append({
            "id": "device", "name": "lab-device", "transport": "connector", "os": "Linux",
            "allowed_roots": [str(self.device_root)], "execution_level": "L0",
            "credential_env": "TEST_DEVICE_KEY",
        })
        # Lower priority number is preferred, so auto-pick would choose this
        # device when the upload's own host has no eligible executor.
        cfg["installations"].append({
            "id": "worker-device", "host_id": "device", "adapter": "codex", "priority": 1,
            "argv": [sys.executable, "-c", "import sys; sys.stdin.read()"],
            "probe_argv": [sys.executable, "--version"],
            "cwd": str(self.device_root), "risk": "write",
        })
        self.app = Service(cfg, base / "data")
        self.app.store.put("device", {"id": "device"})
        self.app.broker._last_seen["device"] = time.time()
        self.app.store.put("probe", {
            "id": "worker-device", "available": True,
            "supervision": "linux-cgroup-cooperative", "at": time.time(),
        })
        self.receives = []
        self.app.broker.request = self._receive
        self.raw = b"notes-for-the-device"
        self.upload = self.app.upload_file("bot-main", {
            "host_id": "local", "name": "notes.txt", "data": b64(self.raw)})

    def tearDown(self):
        self.app.store.close()
        self.tmp.cleanup()

    def _receive(self, host_id, action, payload):
        assert_no_txn_io("broker.request")
        self.assertEqual((host_id, action, payload.get("action")), ("device", "file", "receive"))
        self.receives.append(payload)
        return runner.receive_file({
            "path": payload["path"], "data": payload["data"],
            "allowed_roots": [str(self.device_root)],
        })

    def _work(self, key):
        sent = self.app.send("bot-main", {"text": "use the file", "allow_write": True}, key)
        return sent

    def _submit(self, sent, **extra):
        body = {"prompt": "read the attached notes", "artifact_refs": [self.upload["id"]]}
        body.update(extra)
        return self.app.submit_task("bot-main", sent["work_id"], body)

    def test_named_remote_executor_receives_the_upload(self):
        sent = self._work("remote")
        result = self._submit(sent, installation_id="worker-device")
        task = self.app.store.get("task", result["task_id"])
        self.assertEqual(task["host_id"], "device")
        self.assertEqual(len(task["inputs"]), 1)
        placed_id = task["inputs"][0]["artifact_id"]
        self.assertNotEqual(placed_id, self.upload["id"])
        self.assertEqual(task["inputs"][0]["digest"], self.upload["digest"])
        path = Path(task["inputs"][0]["path"])
        self.assertEqual(path.parent.parent, self.device_root.resolve() / ".pangpang-inbox")
        self.assertEqual(path.read_bytes(), self.raw)
        self.assertEqual(hashlib.sha256(self.raw).hexdigest(), task["inputs"][0]["digest"])
        placed = self.app.store.get("artifact", placed_id)
        self.assertEqual(placed["host_id"], "device")
        self.assertEqual(placed["source"], self.upload["id"])
        self.assertFalse(portable_upload(placed))
        self.assertTrue(portable_upload(self.app.store.get("artifact", self.upload["id"])))
        self.assertEqual(self.app.store.get("artifact", self.upload["id"])["host_id"], "local")
        self.assertEqual(len(self.receives), 1)
        # A second submission reuses the placed bytes.
        again = self._submit(sent, installation_id="worker-device")
        other = self.app.store.get("task", again["task_id"])
        self.assertEqual(other["inputs"][0]["artifact_id"], placed_id)
        self.assertEqual(len(self.receives), 1)

    def test_auto_route_delivers_when_the_upload_host_has_no_executor(self):
        sent = self._work("auto")
        result = self._submit(sent)
        task = self.app.store.get("task", result["task_id"])
        self.assertEqual(task["installation_id"], "worker-device")
        self.assertEqual(Path(task["inputs"][0]["path"]).read_bytes(), self.raw)
        self.assertEqual(len(self.receives), 1)

    def test_auto_route_keeps_an_executor_that_already_has_the_upload(self):
        self.app.probe("codex-local")
        sent = self._work("stay")
        result = self._submit(sent)
        task = self.app.store.get("task", result["task_id"])
        self.assertEqual(task["installation_id"], "codex-local")
        self.assertEqual(task["inputs"][0]["path"], self.upload["path"])
        self.assertEqual(task["inputs"][0]["artifact_id"], self.upload["id"])
        self.assertEqual(self.receives, [])

    def test_refused_receive_is_an_actionable_error_and_creates_no_task(self):
        def refuse(host_id, action, payload):
            assert_no_txn_io("broker.request")
            raise Fault("local_file_receive_disabled")
        self.app.broker.request = refuse
        sent = self._work("refused")
        with self.assertRaises(Fault) as caught:
            self._submit(sent, installation_id="worker-device")
        self.assertEqual(caught.exception.code, "artifact_delivery_failed")
        self.assertIn("allow_file_receive", caught.exception.advice)
        self.assertIn("允许接收文件", caught.exception.advice)
        self.assertIn("我的电脑", caught.exception.advice)
        self.assertIn("lab-device", caught.exception.advice)
        self.assertEqual(self.app.store.find("task"), [])

    def test_offline_device_explains_that_the_upload_cannot_be_delivered(self):
        self.app.broker._last_seen.pop("device", None)
        sent = self._work("offline")
        with self.assertRaises(Fault) as caught:
            self._submit(sent, installation_id="worker-device")
        self.assertEqual(caught.exception.code, "executor_host_offline")
        self.assertIn("offline", caught.exception.advice)
        self.assertIn("lab-device", caught.exception.advice)
        self.assertEqual(self.receives, [])
        self.assertEqual(self.app.store.find("task"), [])

    def test_workspace_reference_is_not_copied(self):
        source = self.local_root / "ref.txt"
        source.write_text("keep", encoding="utf-8")
        imported = self.app.import_file("bot-main", {"host_id": "local", "path": str(source)})
        self.assertEqual(imported["source"], "user_import")
        sent = self._work("import")
        with self.assertRaises(Fault) as caught:
            self.app.submit_task("bot-main", sent["work_id"], {
                "prompt": "read the reference", "installation_id": "worker-device",
                "artifact_refs": [imported["id"]],
            })
        self.assertEqual(caught.exception.code, "artifact_location_conflict")
        self.assertIn("workspace reference", caught.exception.advice)
        self.assertEqual(self.receives, [])
        self.assertEqual(self.app.store.find("task"), [])

    def test_a_workspace_reference_blocks_delivery_of_an_upload(self):
        source = self.local_root / "ref.txt"
        source.write_text("keep", encoding="utf-8")
        imported = self.app.import_file("bot-main", {"host_id": "local", "path": str(source)})
        sent = self._work("mixed")
        with self.assertRaises(Fault) as caught:
            self.app.submit_task("bot-main", sent["work_id"], {
                "prompt": "read both", "installation_id": "worker-device",
                "artifact_refs": [self.upload["id"], imported["id"]],
            })
        self.assertEqual(caught.exception.code, "artifact_location_conflict")
        self.assertEqual(self.receives, [])
        self.assertEqual(self.app.store.find("task"), [])

    def test_changed_upload_bytes_are_not_sent(self):
        Path(self.upload["path"]).write_bytes(b"tampered")
        sent = self._work("tamper")
        with self.assertRaises(Fault) as caught:
            self._submit(sent, installation_id="worker-device")
        self.assertEqual(caught.exception.code, "source_changed")
        self.assertEqual(self.receives, [])
        self.assertEqual(self.app.store.find("task"), [])

    def test_device_digest_must_match_the_upload(self):
        def lie(host_id, action, payload):
            assert_no_txn_io("broker.request")
            got = runner.receive_file({
                "path": payload["path"], "data": payload["data"],
                "allowed_roots": [str(self.device_root)],
            })
            return dict(got, digest="0" * 64)
        self.app.broker.request = lie
        sent = self._work("digest")
        with self.assertRaises(Fault) as caught:
            self._submit(sent, installation_id="worker-device")
        self.assertEqual(caught.exception.code, "transfer_digest_mismatch")
        self.assertEqual(self.app.store.find("task"), [])
        stored = [a for a in self.app.store.find("artifact") if a.get("host_id") == "device"]
        self.assertEqual(stored, [])

    def test_tool_submit_delivers_outside_the_transaction(self):
        sent = self._work("tool")
        runtime = Runtime(self.app)
        tool_call = call(
            "submit_task", prompt="read the attached notes",
            installation_id="worker-device", artifact_refs=[self.upload["id"]],
        )["tool_calls"][0]
        result = runtime.durable_tool({"id": sent["turn_id"]}, tool_call)
        self.assertNotIn("error", result)
        task = self.app.store.get("task", result["task_id"])
        self.assertEqual(Path(task["inputs"][0]["path"]).read_bytes(), self.raw)
        self.assertEqual(len(self.receives), 1)
        replay = runtime.durable_tool({"id": sent["turn_id"]}, tool_call)
        self.assertEqual(replay["task_id"], result["task_id"])
        self.assertEqual(len(self.receives), 1)

    def test_frozen_host_constraint_is_not_delivered_to_the_current_work_host(self):
        sent = self._work("frozen-host")
        work = self.app.store.get("work", sent["work_id"])
        work["required_host_id"] = "device"
        self.app.store.put("work", work)
        turn = self.app.store.get("turn", sent["turn_id"])
        frozen = {"grant_write": True, "required_host_id": "local"}
        turn["authorization"] = frozen
        root_id = turn.get("accounted_root_request_id")
        root = self.app.store.get("root_request", root_id)
        root["authorization"] = dict(frozen)
        self.app.store.put("root_request", root)
        self.app.store.put("turn", turn)
        runtime = Runtime(self.app)
        tool_call = call(
            "submit_task", prompt="read the attached notes",
            artifact_refs=[self.upload["id"]],
        )["tool_calls"][0]
        result = runtime.durable_tool({"id": sent["turn_id"]}, tool_call)
        self.assertEqual(result["error"], "authorization_constraint_conflict")
        self.assertEqual(self.receives, [])
        self.assertEqual(self.app.store.find("task"), [])
        placed = [a for a in self.app.store.find("artifact") if a.get("host_id") == "device"]
        self.assertEqual(placed, [])

    def test_tool_submit_reports_a_refused_receive(self):
        def refuse(host_id, action, payload):
            assert_no_txn_io("broker.request")
            raise Fault("local_file_receive_disabled")
        self.app.broker.request = refuse
        sent = self._work("tool-refuse")
        runtime = Runtime(self.app)
        tool_call = call(
            "submit_task", prompt="read the attached notes",
            installation_id="worker-device", artifact_refs=[self.upload["id"]],
        )["tool_calls"][0]
        result = runtime.durable_tool({"id": sent["turn_id"]}, tool_call)
        self.assertEqual(result["error"], "artifact_delivery_failed")
        self.assertIn("allow_file_receive", result["advice"])
        self.assertIn("允许接收文件", result["advice"])
        self.assertEqual(self.app.store.find("task"), [])

    def _transfer(self, sent, ref=None, host="device", **extra):
        c = call("transfer_artifact", artifact_ref=ref or self.upload["id"],
                 host_id=host, **extra)["tool_calls"][0]
        return Runtime(self.app).durable_tool({"id": sent["turn_id"]}, c)

    def test_pi_tool_round_trip_uses_metadata_only(self):
        from test_model_protocol import Endpoint
        request = call("transfer_artifact", artifact_ref=self.upload["id"], host_id="device")
        endpoint = Endpoint(lambda payload, n: request if n == 1 else {"content": "Copied."})
        self.addCleanup(endpoint.close)
        self.app.config["models"][0]["endpoint"] = endpoint.url
        sent = self._work("pi-copy")
        Runtime(self.app).step()
        turn = self.app.store.get("turn", sent["turn_id"])
        self.assertEqual(turn["status"], "done", turn.get("error"))
        self.assertIn("transfer_artifact", {t["function"]["name"] for t in endpoint.received[0]["tools"]})
        receipt = json.loads(endpoint.received[1]["messages"][-1]["content"])
        self.assertEqual(receipt["status"], "copied")
        self.assertEqual(receipt["digest"], self.upload["digest"])
        self.assertNotIn(b64(self.raw), json.dumps(endpoint.received))
        self.assertEqual(len(self.receives), 1)

    def test_resume_reuses_three_confirmed_receipts_before_dispatch(self):
        self._three_copies_then_dispatch(checkpoint=True)

    def test_eighth_round_ready_after_copies_without_catalog_or_checkpoint(self):
        self._three_copies_then_dispatch(checkpoint=False)

    def _three_copies_then_dispatch(self, *, checkpoint):
        from test_model_protocol import Endpoint
        files = [self.upload] + [self.app.upload_file("bot-main", {
            "host_id": "local", "name": f"notes{i}.txt", "data": b64(bytes([i]))}) for i in (1, 2)]
        sent = self._work("resume")
        wid = sent["work_id"]
        copies = [call("transfer_artifact", host_id="device", artifact_ref=f["id"], purpose="handoff") for f in files]
        plan = [call("read_work", work_id=wid), call("catalog"), call("search_history", query="notes"),
                *copies, call("checkpoint_work", work_id=wid, next_actions=["produce"], blocked_on=[])]
        if not checkpoint:
            plan = [call("read_work", work_id=wid) for _ in range(4)] + copies
        for i, action in enumerate(plan):
            action["tool_calls"][0]["id"] += str(i)
        refs = []

        def reply(payload, n):
            if n <= 7:
                return plan[n - 1]
            if n == 8:
                return {"content": "Ready to start." if checkpoint else "Ready"}
            if n == 9:
                return call("transfer_artifact", host_id="device", artifact_ref=files[0]["id"])
            return call("submit_task", installation_id="worker-device", host_id="device",
                        artifact_refs=refs, prompt="produce")

        ep = Endpoint(reply)
        self.addCleanup(ep.close)
        self.app.config["models"][0]["endpoint"] = ep.url
        rt = Runtime(self.app)
        rt.step()
        self.assertEqual(len(self.receives), 3)
        self.assertEqual([t["function"]["name"] for t in ep.received[7]["tools"]], ["report_outcome"])
        turn, = self.app.store.find("turn", status="queued")
        refs.extend(r["artifact_ref"] for r in turn["copies"])
        self.assertEqual(len(refs), 3)
        rt.step()
        self.assertEqual(len(self.receives), 3)
        task, = self.app.store.find("task")
        self.assertEqual({i["artifact_id"] for i in task["inputs"]}, set(refs))
        self.assertEqual(self.app.store.get("work", wid)["status"], "waiting")
        for ref in refs:
            self.assertIn(ref, ep.received[8]["messages"][0]["content"])

    def test_handoff_cannot_be_settled_by_second_plain_answer(self):
        from test_planner_resume import Script, DONE
        sent = self._work("handoff")
        transfer = call("transfer_artifact", host_id="device", artifact_ref=self.upload["id"], purpose="handoff")
        rt = Runtime(self.app, Script(transfer, dict(DONE, content="Ready"), DONE))
        rt.step()
        rt.step()
        work = self.app.store.get("work", sent["work_id"])
        self.assertEqual(work["error"], "planner_no_progress")
        self.assertEqual(len(self.receives), 1)
        self.assertFalse(self.app.store.find("task"))

    def test_transfer_size_limit_before_read(self):
        source = self.local_root / "large.bin"
        with source.open("wb") as file:
            file.truncate(runner.HARVEST_MAX_FILE_BYTES + 1)
        ref = self.app.import_file("bot-main", {"host_id": "local", "path": str(source)})
        self.assertEqual(self._transfer(self._work("large"), ref["id"])["error"], "transfer_limit_8MiB")
        self.assertEqual(self.receives, [])

    def test_transfer_snapshot_then_submit_by_new_ref(self):
        sent = self._work("snapshot")
        # The workspace was edited after the execution delivered its version.
        path = self.local_root / "report.txt"
        path.write_bytes(b"newer version")
        execution = "exec-" + "a" * 32
        archive = self.app.data / "runs" / execution / "artifacts"
        archive.mkdir(parents=True)
        (archive / self.upload["digest"]).write_bytes(self.raw)
        source = self.app.store.put("artifact", dict(
            id="artifact-snapshot", owner_bot_id="bot-main", work_id=sent["work_id"],
            host_id="local", path=str(path), digest=self.upload["digest"], size=len(self.raw),
            snapshot_execution_id=execution))
        result = self._transfer(sent, source["id"], "lab-device")
        self.assertEqual(result["status"], "copied", result)
        self.assertNotIn("data", result)
        self.assertEqual(self.app.store.find("task"), [])
        self.assertEqual(self.app._route_affinity(self.app.store.get("work", sent["work_id"])),
                         {"host_id": "local", "artifact_host": "local"})
        submitted = self._submit(sent, host_id=result["host_id"], artifact_refs=[result["artifact_ref"]])
        task = self.app.store.get("task", submitted["task_id"])
        self.assertEqual(task["inputs"], [{"artifact_id": result["artifact_ref"],
                         "path": result["path"], "digest": source["digest"]}])
        self.assertEqual(Path(result["path"]).read_bytes(), self.raw)
        self.assertEqual(path.read_bytes(), b"newer version")
        self.assertEqual(len(self.receives), 1)

    def test_transfer_rejects_paths_wrong_kind_and_unscoped_refs(self):
        sent = self._work("paths")
        self.assertEqual(self._transfer(sent, path="/tmp/foo")["error"], "invalid_tool_arguments")
        self.assertEqual(self._transfer(self._work("msg"), sent["message_id"])["error"], "artifact_required")
        child = self.app.create_bot({"name": "Child", "role": "Editor"})["id"]
        other = self.app.send(child, {"text": "copy"}, "other")
        self.assertEqual(self._transfer(other)["error"], "evidence_forbidden")
        self.assertEqual(self._transfer(self._work("same"), host="local")["error"], "same_host_transfer")
        self.assertEqual(self._transfer(self._work("absent"), host="unknown")["error"], "host_not_found")
        self.assertEqual(self.receives, [])

    def test_transfer_honors_current_and_frozen_authority(self):
        for kind, change, expected in [
                ("work", {"grant_write": False}, "transfer_write_forbidden"),
                ("root_request", {"authorization": {"grant_write": False}}, "transfer_write_forbidden"),
                ("turn", {"authorization": {"grant_write": True, "required_host_id": "local"}},
                 "authorization_constraint_conflict"),
                ("work", {"required_installation_id": "codex-local"}, "authorization_constraint_conflict"),
                ("turn", {"route_quality": "fallback"}, "route_confirmation_required"),
                ("work", {"cancel_requested": True}, "work_cancelled")]:
            with self.subTest(kind=kind, change=change):
                sent = self._work(str(change) + kind)
                turn = self.app.store.get("turn", sent["turn_id"])
                key = turn["accounted_root_request_id"] if kind == "root_request" else sent[kind + "_id"]
                self.app.store.put(kind, dict(self.app.store.get(kind, key), **change))
                self.assertEqual(self._transfer(sent)["error"], expected)
        self.app.execution.installations["worker-device"]["allowed_bots"] = ["other"]
        self.assertEqual(self._transfer(self._work("policy"))["error"], "authorization_constraint_conflict")
        self.assertEqual(self.receives, [])

    def test_transfer_does_not_send_to_ambiguous_offline_or_disabled_target(self):
        self.app.execution.hosts["local"]["name"] = "lab-device"
        self.assertEqual(self._transfer(self._work("ambiguous"), host="lab-device")["error"],
                         "ambiguous_host_name")
        self.app.store.put("device", {"id": "device", "allow_file_receive": False})
        self.assertEqual(self._transfer(self._work("disabled"))["reason"], "local_file_receive_disabled")
        self.app.broker._last_seen.pop("device")
        self.assertEqual(self._transfer(self._work("offline"))["reason"], "connector_offline")
        self.assertEqual(self.receives, [])

    def test_transfer_room_and_private_refs_stay_separate(self):
        member = self.app.create_bot({"name": "Reader", "role": "Editor"})["id"]
        project = self.app.create_project("bot-main", {
            "title": "Review", "member_bot_ids": ["bot-main", member], "lead_bot_id": "bot-main"})
        source = self.app.upload_file("bot-main", {"host_id": "local", "project_id": project["id"],
                                      "name": "room.md", "data": b64(self.raw)})
        room = self.app.send_project(project["id"], {"text": "copy room file"}, "room-copy")
        result = self._transfer(room, source["id"])
        self.assertEqual(result.get("status"), "copied", result)
        self.assertEqual(self._transfer(self._work("private"), result["artifact_ref"])["error"],
                         "evidence_forbidden")
        self.assertEqual(len(self.receives), 1)

    def test_transfer_rechecks_authority_after_source_io(self):
        sent = self._work("cancel")
        read = self.app.execution.read_artifact
        def cancel(artifact):
            data = read(artifact)
            work = self.app.store.get("work", sent["work_id"])
            self.app.store.put("work", dict(work, cancel_requested=True))
            return data
        self.app.execution.read_artifact = cancel
        self.assertEqual(self._transfer(sent)["error"], "work_cancelled")
        self.assertEqual(self.receives, [])

    def test_transfer_changed_source_and_invalid_receipt_do_not_publish_copies(self):
        Path(self.upload["path"]).write_bytes(b"changed")
        self.assertEqual(self._transfer(self._work("changed"))["error"], "source_changed")
        self.assertEqual(self.receives, [])
        Path(self.upload["path"]).write_bytes(self.raw)
        for patch, error in [({"digest": "0" * 64}, "transfer_digest_mismatch"),
                             ({"size": 0}, "invalid_transfer_receipt"),
                             ({"path": ""}, "invalid_transfer_receipt")]:
            self.app.broker.request = lambda *args: dict(self._receive(*args), **patch)
            self.assertEqual(self._transfer(self._work(str(patch)))["error"], error)
        self.assertEqual(self.app.store.find("artifact", host_id="device"), [])

    def test_transfer_interrupted_after_receive_cannot_write_twice(self):
        sent = self._work("interrupted")
        def interrupt(*args):
            self._receive(*args)
            raise RuntimeError("stopped before journaling")
        self.app.broker.request = interrupt
        with self.assertRaises(RuntimeError):
            self._transfer(sent)
        result = self._transfer(sent)
        self.assertEqual(result["error"], "transfer_unconfirmed")
        self.assertFalse(result["retryable_in_same_turn"])
        self.assertEqual(len(self.receives), 1)
        self.assertEqual(self.app.store.find("artifact", host_id="device"), [])

    def test_prompt_says_a_chat_upload_can_be_copied(self):
        self.assertIn("source user_upload", PLANNER_SYSTEM)
        self.assertIn("device-local path", PLANNER_SYSTEM)
        self.assertNotIn("machine-A", PLANNER_SYSTEM)
        description = next(t["function"]["description"] for t in Runtime(self.app).tools_for(
            {"bot_id": "bot-main"}) if t["function"]["name"] == "submit_task")
        self.assertIn("copied onto the chosen executor", description)


if __name__ == "__main__":
    unittest.main()
