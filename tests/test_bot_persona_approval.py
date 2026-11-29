"""Model create/update/archive of a Bot persona waits for an exact digest.

Operator HTTP and direct Service calls still write immediately. A model turn
stores one pending proposal. Approving any other digest does not write.
"""
import http.cookiejar
import json
import threading
import unittest
import urllib.error
import urllib.request
import tempfile
from pathlib import Path

from pangpang.http import serve
from pangpang.runtime import Runtime
from pangpang.service import Service
from pangpang.store import Fault, digest
from test_bot_runtime import config


class BotPersonaApprovalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.app = Service(config(self.root), self.root / "data")
        self.runtime = Runtime(self.app)
        self.n = 0

    def tearDown(self):
        self.app.store.close()
        self.tmp.cleanup()

    def turn(self, bot_id="bot-main"):
        self.n += 1
        sent = self.app.send(bot_id, {"text": "请处理岗位"}, "persona-%d" % self.n)
        return self.app.store.get("turn", sent["turn_id"])

    def propose(self, name, body):
        return self.runtime.invoke(self.turn(), name, body)

    def test_model_create_stays_pending_until_exact_digest(self):
        before = [b["id"] for b in self.app.store.find("bot")]
        proposed = self.propose("create_bot", {"name": "编辑", "role": "润色", "instructions": "写得清楚"})
        self.assertEqual(proposed["approval_state"], "pending")
        self.assertFalse(proposed["applied"])
        self.assertEqual([b["id"] for b in self.app.store.find("bot")], before)
        self.assertEqual(self.app.store.get("bot_proposal", proposed["id"])["approval_state"], "pending")
        version = {"action": "create", "bot_id": "", "name": "编辑", "role": "润色",
                   "instructions": "写得清楚", "model_profile": "test"}
        self.assertEqual(proposed["approval_digest"], digest(version))
        self.assertEqual(self.app.bot_proposal_review(proposed)["approval_digest"], digest(version))
        with self.assertRaises(Fault) as stale:
            self.app.approve_bot_proposal(proposed["id"], expected_digest="not-this-version")
        self.assertEqual(stale.exception.status, 409)
        self.assertEqual(stale.exception.code, "bot_proposal_changed_since_review")
        self.assertEqual([b["id"] for b in self.app.store.find("bot")], before)
        saved = self.app.approve_bot_proposal(proposed["id"], expected_digest=proposed["approval_digest"])
        self.assertEqual(saved["name"], "编辑")
        self.assertEqual(saved["instructions"], "写得清楚")
        self.assertEqual(saved["model_profile_id"], "test")
        self.assertEqual(saved["lifecycle"], "active")
        self.assertEqual(self.app.store.get("bot_proposal", proposed["id"])["approval_state"], "applied")
        with self.assertRaises(Fault) as again:
            self.app.approve_bot_proposal(proposed["id"], expected_digest=proposed["approval_digest"])
        self.assertEqual(again.exception.code, "bot_proposal_not_pending")
        self.assertEqual(len([b for b in self.app.store.find("bot") if b["name"] == "编辑"]), 1)

    def test_repeated_create_replaces_the_version_and_stale_digest_fails(self):
        first = self.propose("create_bot", {"name": "编辑", "role": "第一版", "instructions": "甲"})
        second = self.propose("create_bot", {"name": "编辑", "role": "第二版", "instructions": "乙"})
        self.assertEqual(first["id"], second["id"])
        self.assertNotEqual(first["approval_digest"], second["approval_digest"])
        self.assertEqual(len(self.app.store.find("bot_proposal", approval_state="pending")), 1)
        with self.assertRaises(Fault) as stale:
            self.app.approve_bot_proposal(first["id"], expected_digest=first["approval_digest"])
        self.assertEqual(stale.exception.code, "bot_proposal_changed_since_review")
        self.assertEqual(len(self.app.store.find("bot")), 1)
        saved = self.app.approve_bot_proposal(second["id"], expected_digest=second["approval_digest"])
        self.assertEqual(saved["role"], "第二版")
        self.assertEqual(saved["instructions"], "乙")

    def test_model_update_does_not_write_until_approved_and_then_repends_routines(self):
        child = self.app.create_bot({"name": "编辑", "role": "旧角色", "instructions": "旧指令"})
        routine = self.app.create_routine(child["id"], {
            "instruction": "每天汇总", "timezone": "UTC",
            "schedule": {"type": "interval", "minutes": 30}})
        self.assertEqual(routine["approval_state"], "approved")
        proposed = self.propose("update_bot", {
            "bot_id": child["id"], "revision": child["revision"], "instructions": "模型指令"})
        self.assertEqual(self.app.bot(child["id"])["instructions"], "旧指令")
        self.assertEqual(self.app.routine_review(routine)["approval_state"], "approved")
        self.assertEqual(proposed["approval_digest"], digest({
            "action": "update", "bot_id": child["id"], "name": "编辑", "role": "旧角色",
            "instructions": "模型指令", "model_profile": "test"}))
        replaced = self.propose("update_bot", {
            "bot_id": child["id"], "revision": child["revision"], "instructions": "第二版指令"})
        self.assertEqual(proposed["id"], replaced["id"])
        with self.assertRaises(Fault):
            self.app.approve_bot_proposal(proposed["id"], expected_digest=proposed["approval_digest"])
        self.assertEqual(self.app.bot(child["id"])["instructions"], "旧指令")
        self.app.approve_bot_proposal(replaced["id"], expected_digest=replaced["approval_digest"])
        self.assertEqual(self.app.bot(child["id"])["instructions"], "第二版指令")
        self.assertEqual(self.app.routine_review(routine)["approval_state"], "pending")

    def test_operator_edit_stays_immediate_and_approval_still_writes_the_reviewed_version(self):
        child = self.app.create_bot({"name": "编辑", "role": "旧", "instructions": "旧指令"})
        proposed = self.propose("update_bot", {
            "bot_id": child["id"], "revision": child["revision"], "instructions": "模型指令"})
        self.app.update_bot(child["id"], {"instructions": "操作员指令",
                                          "revision": self.app.bot(child["id"])["revision"]})
        self.assertEqual(self.app.bot(child["id"])["instructions"], "操作员指令")
        self.assertEqual(self.app.store.get("bot_proposal", proposed["id"])["instructions"], "模型指令")
        review = self.app.bot_proposal_review(proposed)
        self.app.approve_bot_proposal(proposed["id"], expected_digest=review["approval_digest"])
        self.assertEqual(self.app.bot(child["id"])["instructions"], "模型指令")

    def test_identical_renames_identify_each_target(self):
        first = self.app.create_bot({"name": "甲", "role": "旧甲", "instructions": "指令甲"})
        second = self.app.create_bot({"name": "乙", "role": "旧乙", "instructions": "指令乙"})
        persona = {"name": "同一新名", "role": "新角色", "instructions": "新人设"}
        left = self.propose("update_bot", dict(persona, bot_id=first["id"], revision=first["revision"]))
        right = self.propose("update_bot", dict(persona, bot_id=second["id"], revision=second["revision"]))
        left_view = self.app.bot_proposal_review(left)
        right_view = self.app.bot_proposal_review(right)
        for field in ("name", "role", "instructions", "model_profile_id"):
            self.assertEqual(left_view[field], right_view[field])
        self.assertEqual(left_view["target_name"], "甲")
        self.assertEqual(right_view["target_name"], "乙")
        self.assertEqual(left_view["target_bot_id"], first["id"])
        self.assertEqual(right_view["target_bot_id"], second["id"])
        self.assertNotEqual(left_view["approval_digest"], right_view["approval_digest"])
        self.app.approve_bot_proposal(left_view["id"], expected_digest=left_view["approval_digest"])
        self.assertEqual(self.app.bot(first["id"])["name"], "同一新名")
        self.assertEqual(self.app.bot(first["id"])["role"], "新角色")
        self.assertEqual(self.app.bot(first["id"])["instructions"], "新人设")
        self.assertEqual(self.app.bot(second["id"])["name"], "乙")
        self.assertEqual(self.app.bot(second["id"])["role"], "旧乙")
        self.assertEqual(self.app.bot(second["id"])["instructions"], "指令乙")
        self.assertEqual(self.app.store.get("bot_proposal", right["id"])["approval_state"], "pending")

    def test_pending_update_names_the_bot_after_an_operator_rename(self):
        child = self.app.create_bot({"name": "旧名", "role": "旧角色", "instructions": "旧指令"})
        proposed = self.propose("update_bot", {
            "bot_id": child["id"], "revision": child["revision"],
            "name": "提议名", "role": "新角色", "instructions": "新指令"})
        self.app.update_bot(child["id"], {"name": "操作员改过",
                                          "revision": self.app.bot(child["id"])["revision"]})
        review = self.app.bot_proposal_review(proposed)
        self.assertEqual(review["target_bot_id"], child["id"])
        self.assertEqual(review["target_name"], "操作员改过")
        self.assertEqual(review["name"], "提议名")
        self.assertEqual(review["role"], "新角色")
        self.assertEqual(review["instructions"], "新指令")
        self.assertEqual(review["approval_digest"], proposed["approval_digest"])
        self.app.approve_bot_proposal(proposed["id"], expected_digest=review["approval_digest"])
        saved = self.app.bot(child["id"])
        self.assertEqual(saved["name"], "提议名")
        self.assertEqual(saved["role"], "新角色")
        self.assertEqual(saved["instructions"], "新指令")

    def test_unchanged_update_does_not_open_a_proposal(self):
        child = self.app.create_bot({"name": "编辑", "role": "角色", "instructions": "指令"})
        result = self.propose("update_bot", {
            "bot_id": child["id"], "revision": child["revision"], "instructions": "指令"})
        self.assertEqual(result["approval_state"], "unchanged")
        self.assertEqual(self.app.store.find("bot_proposal"), [])
        self.assertEqual(self.app.bot(child["id"])["instructions"], "指令")

    def test_model_archive_uses_the_live_persona_digest(self):
        child = self.app.create_bot({"name": "编辑", "role": "角色", "instructions": "指令"})
        proposed = self.propose("archive_bot", {"bot_id": child["id"]})
        self.assertEqual(self.app.bot(child["id"])["lifecycle"], "active")
        self.assertEqual(proposed["approval_digest"], digest({
            "action": "archive", "bot_id": child["id"], "name": "编辑", "role": "角色",
            "instructions": "指令", "model_profile": "test"}))
        self.app.update_bot(child["id"], {"name": "新名字", "revision": child["revision"]})
        review = self.app.bot_proposal_review(proposed)
        self.assertEqual(review["name"], "新名字")
        self.assertNotEqual(review["approval_digest"], proposed["approval_digest"])
        with self.assertRaises(Fault) as stale:
            self.app.approve_bot_proposal(proposed["id"], expected_digest=proposed["approval_digest"])
        self.assertEqual(stale.exception.code, "bot_proposal_changed_since_review")
        self.assertEqual(self.app.bot(child["id"])["lifecycle"], "active")
        self.app.approve_bot_proposal(proposed["id"], expected_digest=review["approval_digest"])
        self.assertEqual(self.app.bot(child["id"])["lifecycle"], "archived")

    def test_archive_approve_refuses_while_work_is_active(self):
        child = self.app.create_bot({"name": "在岗", "role": "角色", "instructions": "指令"})
        self.app.send(child["id"], {"text": "还有工作"}, "live-work")
        proposed = self.propose("archive_bot", {"bot_id": child["id"]})
        with self.assertRaises(Fault) as blocked:
            self.app.approve_bot_proposal(proposed["id"], expected_digest=proposed["approval_digest"])
        self.assertEqual(blocked.exception.code, "bot_has_active_work")
        self.assertEqual(self.app.bot(child["id"])["lifecycle"], "active")
        self.assertEqual(self.app.store.get("bot_proposal", proposed["id"])["approval_state"], "pending")

    def test_operator_create_and_archive_withdraw_the_pending_proposal(self):
        created = self.propose("create_bot", {"name": "待批", "role": "角色", "instructions": "指令"})
        operator = self.app.create_bot({"name": "待批", "role": "操作员"})
        self.assertEqual(operator["lifecycle"], "active")
        self.assertEqual(self.app.store.get("bot_proposal", created["id"])["approval_state"], "withdrawn")
        child = self.app.create_bot({"name": "将被归档", "role": "角色", "instructions": "指令"})
        pending = self.propose("update_bot", {
            "bot_id": child["id"], "revision": child["revision"], "instructions": "还没写"})
        self.app.archive(child["id"])
        self.assertEqual(self.app.bot(child["id"])["lifecycle"], "archived")
        self.assertEqual(self.app.store.get("bot_proposal", pending["id"])["approval_state"], "withdrawn")

    def test_operator_paths_do_not_propose(self):
        created = self.app.create_bot({"name": "直接", "role": "角色", "instructions": "指令"})
        self.assertEqual(created["lifecycle"], "active")
        updated = self.app.update_bot(created["id"], {"role": "新角色", "revision": created["revision"]})
        self.assertEqual(updated["role"], "新角色")
        self.assertEqual(self.app.store.find("bot_proposal"), [])
        archived = self.app.archive(created["id"])
        self.assertEqual(archived["lifecycle"], "archived")
        self.assertEqual(self.app.store.find("bot_proposal"), [])

    def test_main_archive_and_child_create_are_refused(self):
        with self.assertRaises(Fault) as main:
            self.propose("archive_bot", {"bot_id": "bot-main"})
        self.assertEqual(main.exception.code, "cannot_archive_main")
        self.assertEqual(self.app.bot("bot-main")["lifecycle"], "active")
        child = self.app.create_bot({"name": "下属", "role": "角色"})
        with self.assertRaises(Fault) as denied:
            self.runtime.invoke(self.turn(child["id"]), "create_bot", {"name": "偷偷", "role": "角色"})
        self.assertEqual(denied.exception.code, "main_bot_required")
        self.assertFalse(any(b["name"] == "偷偷" for b in self.app.store.find("bot")))

    def test_active_name_is_refused_at_propose_time(self):
        self.app.create_bot({"name": "编辑", "role": "已有"})
        with self.assertRaises(Fault) as taken:
            self.propose("create_bot", {"name": "编辑", "role": "另一个"})
        self.assertEqual(taken.exception.code, "bot_name_exists")
        self.assertEqual(self.app.store.find("bot_proposal"), [])

    def test_catalog_lists_the_proposal_and_not_a_bot(self):
        proposed = self.propose("create_bot", {"name": "新岗位", "role": "角色", "instructions": "指令"})
        catalog = self.runtime.invoke(self.turn(), "catalog", {})
        self.assertIn(proposed["id"], [p["id"] for p in catalog["bot_proposals"]])
        self.assertNotIn("新岗位", [b["name"] for b in catalog["bots"]])


class BotPersonaHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.app = Service(config(self.root), self.root / "data")
        self.runtime = Runtime(self.app)
        self.token = "y" * 32
        self.server = serve(self.app, self.token, port=0)
        self.origin = "http://127.0.0.1:" + str(self.server.server_port)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.login()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.app.store.close()
        self.tmp.cleanup()

    def request(self, path, body=None, key="http-persona"):
        headers = {"Origin": self.origin}
        data = None
        if body is not None:
            headers.update({"Content-Type": "application/json", "Idempotency-Key": key})
            data = json.dumps(body).encode()
        req = urllib.request.Request(self.origin + "/api/v1/" + path, data=data, headers=headers)
        return self.client.open(req)

    def login(self):
        with self.request("login", {"token": self.token}, key="login") as response:
            self.assertEqual(response.status, 200)

    def test_panel_create_is_immediate_and_approve_requires_the_snapshot_digest(self):
        with self.request("bots", {"name": "面板", "role": "直接", "instructions": "马上"}, key="create") as response:
            created = json.load(response)
        self.assertEqual(created["lifecycle"], "active")
        self.assertEqual(self.app.store.find("bot_proposal"), [])
        sent = self.app.send("bot-main", {"text": "改人设"}, "http-turn")
        turn = self.app.store.get("turn", sent["turn_id"])
        proposed = self.runtime.invoke(turn, "update_bot", {
            "bot_id": created["id"], "revision": created["revision"], "instructions": "待批指令"})
        self.assertEqual(self.app.bot(created["id"])["instructions"], "马上")
        with self.request("snapshot") as response:
            snap = json.load(response)
        shown = next(p for p in snap["bot_proposals"] if p["id"] == proposed["id"])
        self.assertEqual(shown["approval_state"], "pending")
        self.assertEqual(shown["bot_id"], created["id"])
        self.assertEqual(shown["target_bot_id"], created["id"])
        self.assertEqual(shown["target_name"], "面板")
        self.assertEqual(shown["name"], "面板")
        self.assertEqual(shown["instructions"], "待批指令")
        self.assertEqual(shown["model_profile_id"], "test")
        self.assertEqual(shown["approval_digest"], proposed["approval_digest"])
        self.assertGreaterEqual(snap["attention_summary"]["needs_attention"], 1)
        for key, body in (("stale-empty", {}), ("stale-digest", {"digest": "old"})):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.request("bot-proposals/%s/approve" % proposed["id"], body, key=key)
            self.assertEqual(error.exception.code, 409)
        self.assertEqual(self.app.bot(created["id"])["instructions"], "马上")
        with self.request("bot-proposals/%s/approve" % proposed["id"],
                          {"digest": shown["approval_digest"]}, key="approve") as response:
            approved = json.load(response)
        self.assertEqual(approved["instructions"], "待批指令")
        self.assertEqual(self.app.bot(created["id"])["instructions"], "待批指令")
        with self.request("snapshot") as response:
            after = json.load(response)
        self.assertFalse(any(p["id"] == proposed["id"] for p in after["bot_proposals"]))


if __name__ == "__main__":
    unittest.main()
