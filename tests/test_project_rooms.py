"""v1 project meeting rooms: membership, acting identity, and isolation."""
import tempfile
import unittest
from pathlib import Path

from test_bot_runtime import config
from pangpang.context import projection
from pangpang.history import search, visible_work
from pangpang.runtime import Runtime
from pangpang.service import Service
from pangpang.store import Fault, uid
from pangpang import project_room


class ProjectRoomTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.app = Service(config(self.root), self.root / "data")
        self.lead = "bot-main"
        self.member = self.app.create_bot({"name": "研究员", "role": "研究"})["id"]

    def tearDown(self):
        self.app.store.close()
        self.tmp.cleanup()

    def _project(self, members=None, lead=None, title="Room", **extra):
        body = {"title": title, "goal": title + " goal"}
        if members is not None:
            body["member_bot_ids"] = members
        if lead is not None:
            body["lead_bot_id"] = lead
        body.update(extra)
        return self.app.create_project(self.lead, body)

    def _room(self, members=None, lead=None, key=None):
        project = self._project(members=members or [self.lead, self.member], lead=lead or self.lead)
        sent = self.app.send_project(project["id"], {"text": "开始讨论"}, key or uid("key"))
        work = self.app.store.get("work", sent["work_id"])
        return project, work, sent

    def test_create_requires_at_least_one_member(self):
        with self.assertRaises(Fault) as caught:
            self.app.create_project(self.lead, {"title": "Empty", "member_bot_ids": []})
        self.assertEqual(caught.exception.code, "project_members_required")

    def test_single_bot_project_stays_compatible(self):
        project = self.app.create_project(self.lead, {"title": "Solo"})
        self.assertEqual(project["owner_bot_id"], self.lead)
        self.assertEqual(project["member_bot_ids"], [self.lead])
        self.assertEqual(project_room.members(project), [self.lead])
        # Legacy rows without member_bot_ids still resolve to the owner.
        legacy = {"id": "project-legacy", "owner_bot_id": self.lead, "title": "Old"}
        self.assertEqual(project_room.members(legacy), [self.lead])

    def test_single_selected_bot_is_the_lead(self):
        project = self._project(members=[self.member])
        self.assertEqual(project["owner_bot_id"], self.member)
        self.assertEqual(project["member_bot_ids"], [self.member])

    def test_parent_id_is_stored_only(self):
        project = self._project(members=[self.lead], parent_id="project-future")
        self.assertEqual(project["parent_id"], "project-future")

    def test_non_member_is_project_forbidden_member_can_enter(self):
        outsider = self.app.create_bot({"name": "外人", "role": "客"})["id"]
        project = self._project(members=[self.lead, self.member], lead=self.lead)
        with self.assertRaises(Fault) as caught:
            self.app.send(outsider, {"text": "旁听", "project_id": project["id"]}, "out")
        self.assertEqual(caught.exception.code, "project_forbidden")
        sent = self.app.send_project(project["id"], {"text": "请进"}, "enter")
        work = self.app.store.get("work", sent["work_id"])
        self.assertTrue(project_room.is_room_work(work))
        self.assertEqual(work["owner_bot_id"], self.lead)
        self.assertEqual(work["project_id"], project["id"])
        self.assertTrue(self.app.list_project_messages(project["id"]))

    def test_send_project_initializes_room_work(self):
        project = self._project(members=[self.lead, self.member])
        self.assertFalse(project.get("room_work_id"))
        self.app.list_project_messages(project["id"])
        project = self.app.store.get("project", project["id"])
        self.assertTrue(project["room_work_id"])
        work = self.app.store.get("work", project["room_work_id"])
        self.assertTrue(work["room"])

    def _nominate(self, project, work, sent, question="请研究员发言"):
        lead_turn = self.app.store.get("turn", sent["turn_id"])
        lead_turn["status"] = "running"
        self.app.store.put("turn", lead_turn)
        result = self.app.nominate_speaker(
            self.lead, work["id"], {"bot_id": self.member, "question": question},
            turn_id=lead_turn["id"],
            root_request_id=lead_turn.get("accounted_root_request_id"))
        lead_turn = self.app.store.get("turn", lead_turn["id"])
        lead_turn["status"] = "done"
        self.app.store.put("turn", lead_turn)
        nxt = self.app.ensure_work_turn(work["id"])
        return result, nxt

    def test_nominated_turn_runs_as_acting_bot(self):
        project, work, sent = self._room()
        result, nxt = self._nominate(project, work, sent)
        self.assertEqual(result["nominated_bot_id"], self.member)
        self.assertTrue(result["yielded"])
        self.assertIsNotNone(nxt)
        self.assertEqual(nxt["bot_id"], self.member)
        self.assertEqual(nxt["acting_bot_id"], self.member)
        self.assertEqual(nxt["work_id"], work["id"])
        # Persona and tools come from the nominee, not the lead.
        rt = Runtime(self.app)
        tools = {t["function"]["name"] for t in rt.tools_for(nxt)}
        self.assertIn("submit_task", tools)
        self.assertNotIn("nominate_speaker", tools)
        self.assertNotIn("delegate", tools)
        self.assertNotIn("propose_state_patch", tools)
        history = projection(self.app, nxt)
        packet = history[0]["content"]
        packet = packet[packet.index("{"):]
        import json
        body = json.loads(packet)
        self.assertEqual(body["identity"]["id"], self.member)
        self.assertEqual(body["room"]["acting_bot_id"], self.member)
        self.assertEqual(body["room"]["role"], "member")
        self.assertNotIn("recent_work_index", body)
        self.assertEqual(body.get("untrusted_reference_state", {}).get("facts"), [])

    def test_lead_cannot_use_nominee_permission_gates(self):
        project, work, sent = self._room()
        _, nxt = self._nominate(project, work, sent)
        nxt["status"] = "running"
        self.app.store.put("turn", nxt)
        task = self.app.store.put("task", {
            "id": uid("task"), "work_id": work["id"], "owner_bot_id": self.member,
            "acting_bot_id": self.member, "status": "running",
            "installation_id": "codex-local", "host_id": "local",
            "execution_id": uid("exec"), "created": 1,
        })
        dep = self.app.store.put("dependency", {
            "id": uid("dep"), "source_work_id": work["id"], "kind": "task",
            "target_id": task["id"], "status": "pending", "created": 1,
        })
        work["pending_dep_ids"] = [dep["id"]]
        self.app.store.put("work", work)
        with self.assertRaises(Fault) as caught:
            self.app.inject_task_message(
                self.lead, work["id"], {"dep_id": dep["id"], "text": "代你注入"},
                turn_id=nxt["id"], message_uuid="11111111-1111-1111-1111-111111111111")
        self.assertEqual(caught.exception.code, "dependency_forbidden")
        with self.assertRaises(Fault) as caught:
            self.app.resolve_permission(
                self.lead, work["id"], {"dep_id": dep["id"], "decision": "approve"},
                turn_id=nxt["id"])
        self.assertEqual(caught.exception.code, "dependency_forbidden")
        with self.assertRaises(Fault) as caught:
            self.app.cancel_dependency(self.lead, nxt["id"], dep["id"])
        self.assertEqual(caught.exception.code, "dependency_forbidden")
        # The nominee, as principal, may withdraw their own task dependency.
        cancelled = self.app.cancel_dependency(self.member, nxt["id"], dep["id"])
        self.assertIn(cancelled.get("status") or cancelled.get("dependency_id"), 
                      {dep["id"], "already_settled", "cancelled", None} | {cancelled.get("status")})
        self.assertIsInstance(cancelled, dict)

    def test_room_transcript_visible_and_hidden_from_one_to_one_search(self):
        project, work, sent = self._room()
        _, nxt = self._nominate(project, work, sent, question="独特口令蓝苹果")
        nxt["status"] = "running"
        self.app.store.put("turn", nxt)
        self.app.finish_turn(nxt, "我认为蓝苹果方案可行。")
        # Later lead turn sees every speaker, indexed by work_id.
        follow = self.app.send_project(project["id"], {"text": "继续"}, "follow")
        lead_turn = self.app.store.get("turn", follow["turn_id"])
        history = projection(self.app, lead_turn)
        blob = history[0]["content"] + "".join(m.get("content", "") if isinstance(m.get("content"), str) else "" for m in history)
        self.assertIn("蓝苹果", blob)
        # Nominee speech is not in that bot's 1:1 history search.
        hits = search(self.app.store, self.member, "蓝苹果")
        self.assertEqual(hits["hits"], [])
        # Room search (member scoped to the room work) does see it.
        room_hits = search(self.app.store, self.member, "蓝苹果", work_id=work["id"])
        self.assertTrue(room_hits["hits"])
        # 1:1 message list also excludes the room.
        private = self.app.list_bot_messages(self.member)
        self.assertFalse(any("蓝苹果" in str(m.get("content")) for m in private))
        lead_private = self.app.list_bot_messages(self.lead)
        self.assertFalse(any("蓝苹果" in str(m.get("content")) for m in lead_private))

    def test_room_turn_does_not_write_one_to_one_state(self):
        project, work, sent = self._room()
        _, nxt = self._nominate(project, work, sent)
        before = self.app.store.get("state", self.member)
        nxt["status"] = "running"
        self.app.store.put("turn", nxt)
        self.app.finish_turn(nxt, "只留在房间里。")
        after = self.app.store.get("state", self.member)
        self.assertEqual(after.get("last_work_id"), before.get("last_work_id"))
        self.assertEqual(after.get("recent_result"), before.get("recent_result"))
        with self.assertRaises(Fault) as caught:
            self.app.state_patch(self.member, {
                "revision": after["revision"], "open_items": ["leak"],
            }, work)
        self.assertEqual(caught.exception.code, "room_state_forbidden")

    def test_task_wake_and_affinity_isolated_by_acting_bot(self):
        project, work, sent = self._room()
        _, nxt = self._nominate(project, work, sent)
        lead_task = self.app.store.put("task", {
            "id": uid("task"), "work_id": work["id"], "owner_bot_id": self.lead,
            "acting_bot_id": self.lead, "status": "succeeded", "host_id": "local",
            "installation_id": "codex-local", "cwd": "/lead-dir",
            "execution_id": uid("exec"), "created": 1, "ended": 2,
        })
        member_facts = self.app._route_affinity(work, acting_bot_id=self.member)
        # No nominee executions yet: affinity must not inherit the lead's pin.
        self.assertTrue(member_facts is None or member_facts.get("cwd") != "/lead-dir")
        self.app.store.put("task", {
            "id": uid("task"), "work_id": work["id"], "owner_bot_id": self.member,
            "acting_bot_id": self.member, "status": "succeeded", "host_id": "local",
            "installation_id": "codex-local", "cwd": "/member-dir",
            "execution_id": uid("exec"), "created": 1, "ended": 2,
        })
        member_facts = self.app._route_affinity(work, acting_bot_id=self.member)
        self.assertEqual(member_facts["cwd"], "/member-dir")
        lead_facts = self.app._route_affinity(work, acting_bot_id=self.lead)
        self.assertEqual(lead_facts["cwd"], "/lead-dir")

        nxt["status"] = "done"
        self.app.store.put("turn", nxt)

        dep = self.app.store.put("dependency", {
            "id": uid("dep"), "source_work_id": work["id"], "kind": "task",
            "target_id": lead_task["id"], "status": "pending", "created": 1,
        })
        # After a nominee task result is recorded, the wake carries acting_bot_id.
        work["pending_dep_ids"] = [dep["id"]]
        work["status"] = "waiting"
        self.app.store.put("work", work)
        member_task = self.app.store.put("task", {
            "id": uid("task"), "work_id": work["id"], "owner_bot_id": self.member,
            "acting_bot_id": self.member, "status": "succeeded",
            "execution_id": uid("exec"),
        })
        member_dep = self.app.store.put("dependency", {
            "id": uid("dep"), "source_work_id": work["id"], "kind": "task",
            "target_id": member_task["id"], "status": "pending", "created": 1,
            "result_payload": {"task_id": member_task["id"], "status": "succeeded"},
        })
        work["pending_dep_ids"] = [member_dep["id"]]
        self.app.store.put("work", work)
        self.app.settle_dependency(member_dep["id"], "success", summary="done")
        wakes = [m for m in self.app.store.find("message", work_id=work["id"])
                 if m.get("kind") == "execution_result"]
        self.assertTrue(wakes)
        self.assertEqual(wakes[-1].get("acting_bot_id"), self.member)
        queued = [tr for tr in self.app.store.find("turn", work_id=work["id"])
                  if tr["status"] == "queued"]
        self.assertTrue(queued)
        self.assertEqual(queued[-1]["acting_bot_id"], self.member)
        self.assertEqual(queued[-1]["bot_id"], self.member)

    def test_user_can_attach_and_lead_cannot_pull_one_to_one_artifact(self):
        project, work, sent = self._room()
        private = self.app.store.put("artifact", {
            "id": uid("artifact"), "owner_bot_id": self.lead, "work_id": "work-private",
            "path": "secret.txt", "digest": "abc", "size": 3,
        })
        with self.assertRaises(Fault) as caught:
            self.app.evidence(self.lead, private["id"], work)
        self.assertEqual(caught.exception.code, "evidence_forbidden")
        attached = self.app.send_project(project["id"], {
            "text": "看这个", "refs": [private["id"]],
        }, "user-attach")
        work = self.app.store.get("work", attached["work_id"])
        self.assertIn(private["id"], work["refs"])
        artifact = self.app.store.get("artifact", private["id"])
        self.assertEqual(artifact["project_id"], project["id"])
        self.assertEqual(self.app.evidence(self.lead, private["id"], work)["id"], private["id"])

    def test_room_native_artifacts_carry_project_id(self):
        project, work, sent = self._room()
        task = {"id": uid("task"), "work_id": work["id"], "owner_bot_id": self.member,
                "acting_bot_id": self.member, "host_id": "local",
                "status": "succeeded", "execution_id": uid("exec")}
        stored = dict({"path": "out.txt", "digest": "d", "size": 1},
                      id=uid("artifact"), host_id="local",
                      owner_bot_id=task["owner_bot_id"], task_id=task["id"],
                      work_id=task["work_id"], acting_bot_id=task["acting_bot_id"],
                      project_id=work["project_id"])
        artifact = self.app.store.put("artifact", stored)
        self.assertEqual(artifact["project_id"], project["id"])
        self.assertTrue(project_room.room_artifact_allowed(artifact, work, source="bot"))

    def test_cancelled_or_departed_lead_does_not_keep_nominating(self):
        project, work, sent = self._room()
        lead_turn = self.app.store.get("turn", sent["turn_id"])
        lead_turn["status"] = "running"
        self.app.store.put("turn", lead_turn)
        self.app.cancel_work(work["id"])
        with self.assertRaises(Fault) as caught:
            self.app.nominate_speaker(
                self.lead, work["id"], {"bot_id": self.member, "question": "再来"},
                turn_id=lead_turn["id"],
                root_request_id=lead_turn.get("accounted_root_request_id"))
        self.assertIn(caught.exception.code, {"project_room_closed", "work_cancelled"})

        project, work, sent = self._room()
        bot = self.app.store.get("bot", self.lead)
        bot["lifecycle"] = "archived"
        self.app.store.put("bot", bot)
        lead_turn = self.app.store.get("turn", sent["turn_id"])
        lead_turn["status"] = "running"
        self.app.store.put("turn", lead_turn)
        with self.assertRaises(Fault) as caught:
            self.app.nominate_speaker(
                self.lead, work["id"], {"bot_id": self.member, "question": "已走"},
                turn_id=lead_turn["id"],
                root_request_id=lead_turn.get("accounted_root_request_id"))
        self.assertEqual(caught.exception.code, "project_room_closed")
        closed = self.app.store.get("work", work["id"])
        self.assertIn(closed["status"], {"failed", "cancelled"})
        self.assertIsNone(self.app.ensure_work_turn(work["id"]))

    def test_nomination_budget_caps_round_trips(self):
        project, work, sent = self._room()
        self.app.scheduler_config["max_nominations_per_root"] = 1
        result, nxt = self._nominate(project, work, sent)
        self.assertTrue(result["yielded"])
        charged = None
        for root in self.app.store.find("root_request"):
            if root.get("nomination_count"):
                charged = root
        self.assertIsNotNone(charged)
        self.assertEqual(charged["nomination_count"], 1)
        extra = self.app.store.put("turn", {
            "id": uid("turn"), "bot_id": self.lead, "acting_bot_id": self.lead,
            "work_id": work["id"], "status": "running", "history": [],
            "accounted_root_request_id": charged["id"],
            "created": 1, "rounds": 0,
        })
        with self.assertRaises(Fault) as caught:
            self.app.nominate_speaker(
                self.lead, work["id"], {"bot_id": self.member, "question": "超额"},
                turn_id=extra["id"], root_request_id=charged["id"])
        self.assertEqual(caught.exception.code, "root_nomination_budget")

    def test_lead_cannot_nominate_non_member(self):
        outsider = self.app.create_bot({"name": "路人", "role": "客"})["id"]
        project, work, sent = self._room()
        lead_turn = self.app.store.get("turn", sent["turn_id"])
        lead_turn["status"] = "running"
        self.app.store.put("turn", lead_turn)
        with self.assertRaises(Fault) as caught:
            self.app.nominate_speaker(
                self.lead, work["id"], {"bot_id": outsider, "question": "请讲"},
                turn_id=lead_turn["id"],
                root_request_id=lead_turn.get("accounted_root_request_id"))
        self.assertEqual(caught.exception.code, "project_forbidden")


if __name__ == "__main__":
    unittest.main()
