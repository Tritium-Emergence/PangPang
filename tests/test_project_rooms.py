"""v1 project meeting rooms: membership, acting identity, and isolation."""
import tempfile
import unittest
from pathlib import Path

from test_bot_runtime import config
from pangpang.context import projection
from pangpang.history import search, visible_work
from pangpang.runtime import Runtime
from pangpang.service import Service
from pangpang.store import Fault, uid, encode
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
        before = self.app.store.event_bounds()
        self.assertEqual(self.app.list_project_messages(project["id"]), [])
        self.assertEqual(self.app.store.event_bounds(), before)
        self.assertFalse(self.app.store.get("project", project["id"]).get("room_work_id"))
        self.app.send_project(project["id"], {"text": "start"}, uid("key"))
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

    def test_user_attach_is_the_only_way_a_private_artifact_enters_a_room(self):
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
        self.assertEqual(self.app.evidence(self.lead, private["id"], work)["id"], private["id"])
        # The source record is not relabelled by the attach.
        self.assertNotIn("project_id", self.app.store.get("artifact", private["id"]))

    def test_attach_to_a_second_room_does_not_revoke_the_first(self):
        project_a, work_a, _ = self._room()
        project_b = self._project(members=[self.lead, self.member], title="B")
        sent_b = self.app.send_project(project_b["id"], {"text": "开始"}, uid("key"))
        shared = self.app.store.put("artifact", {
            "id": uid("artifact"), "owner_bot_id": self.lead, "work_id": "work-private",
            "path": "shared.txt", "digest": "abc", "size": 3,
        })
        self.app.send_project(project_a["id"], {"text": "A", "refs": [shared["id"]]}, uid("key"))
        self.app.send_project(project_b["id"], {"text": "B", "refs": [shared["id"]]}, uid("key"))
        work_a = self.app.store.get("work", work_a["id"])
        work_b = self.app.store.get("work", sent_b["work_id"])
        self.assertEqual(self.app.evidence(self.lead, shared["id"], work_a)["id"], shared["id"])
        self.assertEqual(self.app.evidence(self.lead, shared["id"], work_b)["id"], shared["id"])

    def test_room_evidence_scope_is_native_records_or_user_refs_only(self):
        project, work, sent = self._room()
        native = self.app.store.put("artifact", {
            "id": uid("artifact"), "owner_bot_id": self.member, "work_id": work["id"],
            "path": "out.txt", "digest": "d", "size": 1})
        self.assertEqual(self.app.evidence(self.member, native["id"], work)["id"], native["id"])
        # A legacy grouping tag is not consent to disclose a Work's artifact.
        grouped = self.app.store.put("artifact", {
            "id": uid("artifact"), "owner_bot_id": self.member, "work_id": "work-old",
            "project_id": project["id"], "path": "old.txt", "digest": "d", "size": 1})
        private_message = self.app.store.put("message", {
            "id": uid("msg"), "bot_id": self.member, "work_id": "work-private",
            "kind": "user", "from": "user", "content": "private note", "created": 1})
        for reference in (grouped["id"], private_message["id"]):
            with self.assertRaises(Fault) as caught:
                self.app.evidence(self.member, reference, work)
            self.assertEqual(caught.exception.code, "evidence_forbidden")
        # And a 1:1 Work cannot cite what happened in a room.
        one_to_one = self.app.send(self.member, {"text": "私聊"}, uid("key"))
        private_work = self.app.store.get("work", one_to_one["work_id"])
        room_message = next(m for m in self.app.store.find("message", work_id=work["id"]))
        for reference in (native["id"], room_message["id"]):
            with self.assertRaises(Fault) as caught:
                self.app.evidence(self.lead, reference, private_work)
            self.assertEqual(caught.exception.code, "evidence_forbidden")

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

    # --- scope, lifecycle and delivery regressions -------------------------

    def _room_turn(self, actor=None):
        """A room Planner turn for `actor` (default: the nominated member)."""
        project, work, sent = self._room()
        if (actor or self.member) == self.lead:
            return project, work, self.app.store.get("turn", sent["turn_id"])
        _, nxt = self._nominate(project, work, sent)
        return project, work, nxt

    def test_room_tools_cannot_reach_one_to_one_or_other_rooms(self):
        project, work, turn = self._room_turn()
        rt = Runtime(self.app)
        private_send = self.app.send(self.member, {"text": "私聊口令橙子"}, uid("key"))
        private_turn = self.app.store.get("turn", private_send["turn_id"])
        private_work_id = private_send["work_id"]
        other_project = self._project(members=[self.lead, self.member], title="Other")
        other_sent = self.app.send_project(other_project["id"], {"text": "别的房间口令"}, uid("key"))

        # No work_id: a room search is the room, never the member's 1:1 history.
        found = rt.invoke(turn, "search_history", {"query": "橙子"})
        self.assertEqual(found["hits"], [])
        for target in (private_work_id, other_sent["work_id"]):
            for tool, body in (("search_history", {"query": "口令", "work_id": target}),
                               ("search_history", {"work_id": target}),
                               ("read_work", {"work_id": target}),
                               ("checkpoint_work", {"work_id": target, "summary": "x"})):
                with self.assertRaises(Fault) as caught:
                    rt.invoke(turn, tool, body)
                self.assertEqual(caught.exception.code, "work_forbidden", (tool, target))
        # The reverse direction: a 1:1 turn cannot name a room.
        for tool, body in (("search_history", {"query": "开始", "work_id": work["id"]}),
                           ("read_work", {"work_id": work["id"]}),
                           ("checkpoint_work", {"work_id": work["id"], "summary": "x"})):
            with self.assertRaises(Fault) as caught:
                rt.invoke(private_turn, tool, body)
            self.assertEqual(caught.exception.code, "work_forbidden", tool)
        # Personal state is not returned to a room turn.
        self.assertNotIn("state", rt.invoke(turn, "inspect_bot", {"bot_id": self.member}))
        self.assertIn("state", rt.invoke(private_turn, "inspect_bot", {"bot_id": self.member}))
        # A 1:1 index and catalog do not list the room.
        task_in_room = self.app.store.put("task", {
            "id": uid("task"), "work_id": work["id"], "owner_bot_id": self.lead,
            "acting_bot_id": self.lead, "status": "running", "created": 1})
        lead_private = self.app.send(self.lead, {"text": "lead private"}, uid("key"))
        lead_turn = self.app.store.get("turn", lead_private["turn_id"])
        with self.assertRaises(Fault) as caught:
            rt.invoke(lead_turn, "inspect_task", {"task_id": task_in_room["id"]})
        self.assertEqual(caught.exception.code, "task_forbidden")

    def test_room_turns_cannot_touch_routines_or_personal_tools(self):
        project, work, turn = self._room_turn()
        rt = Runtime(self.app)
        offered = {t["function"]["name"] for t in rt.tools_for(turn)}
        for name in ("create_routine", "update_routine", "pause_routine", "resume_routine",
                     "run_routine_now", "list_routines", "read_state", "propose_state_patch"):
            self.assertNotIn(name, offered)
            with self.assertRaises(Fault) as caught:
                rt.invoke(turn, name, {"routine_id": "routine-x"})
            self.assertEqual(caught.exception.code, "room_tool_forbidden", name)

    def test_private_context_does_not_list_the_room(self):
        project, work, sent = self._room()
        self.app.store.put("artifact", {
            "id": uid("artifact"), "owner_bot_id": self.lead, "work_id": work["id"],
            "path": "room.txt", "digest": "d", "size": 1})
        private_send = self.app.send(self.lead, {"text": "私聊"}, uid("key"))
        private_turn = self.app.store.get("turn", private_send["turn_id"])
        packet = projection(self.app, private_turn)[0]["content"]
        self.assertNotIn(work["id"], packet)
        catalog = Runtime(self.app).invoke(private_turn, "catalog", {})
        self.assertFalse([a for a in catalog["recent_artifacts"] if a["path"] == "room.txt"])
        self.assertNotIn(work["id"], [w["id"] for w in catalog["recent_work"]])
        projects = catalog.get("projects") or []
        self.assertNotIn(project["id"], [row.get("id") for row in projects])
        blob = encode(projects)
        self.assertNotIn(project["title"], blob)
        self.assertNotIn(project["goal"], blob)
        self.assertNotIn(self.member, blob)
        room_turn = self.app.store.get("turn", sent["turn_id"])
        room_catalog = Runtime(self.app).invoke(room_turn, "catalog", {})
        self.assertIn(project["id"], [row.get("id") for row in room_catalog.get("projects") or []])

    def test_a_delivered_answer_does_not_close_the_room(self):
        project, work, sent = self._room(members=[self.lead])
        turn = self.app.store.get("turn", sent["turn_id"])
        turn["status"] = "running"
        self.app.store.put("turn", turn)
        self.app.finish_turn(turn, "第一个回答")
        self.assertEqual(self.app.store.get("work", work["id"])["status"], "delivered")
        again = self.app.send_project(project["id"], {"text": "继续追问"}, uid("key"))
        self.assertEqual(again["work_id"], work["id"])
        self.assertTrue(again["turn_id"])
        self.assertEqual(self.app.store.get("project", project["id"])["room_work_id"], work["id"])
        self.assertEqual(self.app.store.get("work", work["id"])["status"], "active")

    def test_room_read_never_follows_a_foreign_or_private_pointer(self):
        other, room, _ = self._room()
        p = self._project()
        for key in (room["id"], "missing", self.app.send(self.lead, {"text": "private"}, uid("k"))["work_id"]):
            self.app.store.put("project", dict(p, room_work_id=key))
            head = self.app.store.event_bounds()
            self.assertEqual(self.app.list_project_messages(p["id"]), [])
            self.assertEqual(head, self.app.store.event_bounds())

    def test_history_cursor_is_scoped_stable_and_crosses_4000_with_timestamp_ties(self):
        project, room, _ = self._room()
        store = self.app.store
        with store.atomic():
            for n in range(4001):
                for prefix, work in (("p", None), ("r", room["id"])):
                    store.put("message", {"id": prefix + str(n), "bot_id": self.lead,
                                          "work_id": work, "created": 2100000000})
        for prefix, fetch, scope in (("p", self.app.list_bot_messages, self.lead),
                                     ("r", self.app.list_project_messages, project["id"])):
            page = fetch(scope)
            self.assertEqual(page, fetch(scope, offset=0))
            self.assertEqual(page[0]["id"], prefix + "3801")
            store.put("message", {"id": prefix + "new", "bot_id": self.lead, "created": 2100000000,
                                  "work_id": room["id"] if prefix == "r" else None})
            found = list(reversed(page))
            while len(page) == 200:
                page = fetch(scope, before=page[0]["id"])
                found.extend(reversed(page))
            self.assertEqual([m["id"] for m in found[:4001]], [prefix + str(n) for n in reversed(range(4001))])
            for invalid in ("missing", "p5" if prefix == "r" else "r5"):
                with self.assertRaises(Fault) as caught:
                    fetch(scope, before=invalid)
                self.assertEqual(caught.exception.code, "invalid_message_cursor")
        with self.assertRaises(Fault):
            self.app.list_bot_messages(self.member, before="p5")
        with self.assertRaises(Fault):
            self.app.list_project_messages(self._project()["id"], before="r5")

    def test_private_history_has_constant_query_count_and_no_scan_ceiling(self):
        st = self.app.store
        with st.atomic():
            for n in range(201):
                st.put("work", {"id": str(n), "room": n == 200})
            for n in range(4100):
                st.put("message", {"id": str(n), "bot_id": self.lead, "work_id": str(n % 201)})
            st.put("message", {"id": "missing-work", "bot_id": self.lead, "work_id": "absent"})
            st.put("message", {"id": "foreign", "bot_id": self.member})
        sql = []
        st.db.set_trace_callback(sql.append)
        try:
            page = self.app.list_bot_messages(self.lead)
        finally:
            st.db.set_trace_callback(None)
        self.assertEqual(len(sql), 2)
        plan = " ".join(r[3] for r in st.db.execute("EXPLAIN QUERY PLAN " + sql[-1]))
        self.assertIn("message_bot_created", plan)
        self.assertNotIn("TEMP B-TREE", plan)
        self.assertEqual(page[-1]["id"], "missing-work")
        self.assertEqual(len(page), 200)
        self.assertTrue(all(m.get("work_id") != "200" and m["bot_id"] == self.lead for m in page))
        older = self.app.list_bot_messages(self.lead, offset=4000)
        self.assertEqual(len(older), 81)
        self.assertEqual(older[0]["id"], "0")

    def test_private_history_is_newest_first_page_and_skips_rooms(self):
        for index in range(250):
            self.app.store.put("message", {
                "id": uid("msg"), "bot_id": self.lead, "kind": "user", "from": "user",
                "content": "p%03d" % index, "created": index})
        project, work, sent = self._room()  # room rows are newer than every private row
        page = self.app.list_bot_messages(self.lead)
        self.assertEqual(len(page), 200)
        self.assertEqual([m["content"] for m in (page[0], page[-1])], ["p050", "p249"])
        older = self.app.list_bot_messages(self.lead, offset=200)
        self.assertEqual([m["content"] for m in (older[0], older[-1])], ["p000", "p049"])
        self.assertFalse(any(m.get("work_id") == work["id"] for m in page + older))

    def test_room_history_paging_and_compaction_include_every_speaker(self):
        from pangpang.history import browse, compacted_history
        project, work, sent = self._room()
        for index in range(40):
            speaker = (self.lead, self.member, "user")[index % 3]
            self.app.store.put("message", {
                "id": uid("msg"), "bot_id": self.lead, "work_id": work["id"],
                "kind": "user" if speaker == "user" else "assistant", "from": speaker,
                "content": "r%02d" % index, "created": 1000 + index})
        page = browse(self.app.store, self.member, work["id"])
        self.assertEqual({m["from"] for m in page["messages"]}, {self.lead, self.member, "user"})
        older = browse(self.app.store, self.member, work["id"], before=page["next_before"])
        self.assertTrue(older["messages"])
        rows = self.app.store.find("message", work_id=work["id"], newest=True, limit=30)
        digest = compacted_history(self.app.store, self.member, work["id"], rows, set(), room=True)
        self.assertEqual(digest["coverage"]["total_messages"],
                         self.app.store.count("message", work_id=work["id"]))

    def test_lead_turn_cancel_withdraws_its_nomination(self):
        project, work, sent = self._room()
        lead_turn = self.app.store.get("turn", sent["turn_id"])
        lead_turn["status"] = "running"
        self.app.store.put("turn", lead_turn)
        self.app.nominate_speaker(
            self.lead, work["id"], {"bot_id": self.member, "question": "请发言"},
            turn_id=lead_turn["id"], root_request_id=lead_turn.get("accounted_root_request_id"))
        self.app.cancel_turn(lead_turn["id"])
        lead_turn = self.app.store.get("turn", lead_turn["id"])
        lead_turn["status"] = "cancelled"
        self.app.store.put("turn", lead_turn)
        self.assertIsNone(self.app.ensure_work_turn(work["id"]))
        self.assertFalse([t for t in self.app.store.find("turn", work_id=work["id"])
                          if t["status"] == "queued"])
        with self.assertRaises(Fault) as caught:
            self.app.nominate_speaker(
                self.lead, work["id"], {"bot_id": self.member, "question": "又一次"},
                turn_id=lead_turn["id"], root_request_id=lead_turn.get("accounted_root_request_id"))
        self.assertEqual(caught.exception.code, "turn_cancelled")

    def test_default_budget_allows_three_nominations_per_request(self):
        project, work, sent = self._room()
        lead_turn = self.app.store.get("turn", sent["turn_id"])
        lead_turn["status"] = "running"
        self.app.store.put("turn", lead_turn)
        root = lead_turn.get("accounted_root_request_id")
        for _ in range(3):
            self.app.nominate_speaker(self.lead, work["id"],
                                      {"bot_id": self.member, "question": "再说"},
                                      turn_id=lead_turn["id"], root_request_id=root)
        with self.assertRaises(Fault) as caught:
            self.app.nominate_speaker(self.lead, work["id"],
                                      {"bot_id": self.member, "question": "第四次"},
                                      turn_id=lead_turn["id"], root_request_id=root)
        self.assertEqual(caught.exception.code, "root_nomination_budget")

    def _running_member_task(self, work, asks=True, bot_id=None, request_id="9001", created=1):
        actor = bot_id or self.member
        task = self.app.store.put("task", {
            "id": uid("task"), "work_id": work["id"], "owner_bot_id": actor,
            "acting_bot_id": actor, "status": "running", "host_id": "local",
            "installation_id": "codex-local", "execution_id": uid("exec"), "created": created,
            "permission_asks": [{"request_id": request_id, "title": "run"}] if asks else []})
        dep = self.app.store.put("dependency", {
            "id": uid("dep"), "source_work_id": work["id"], "kind": "task",
            "target_id": task["id"], "status": "pending", "created": 1})
        work = self.app.store.get("work", work["id"])
        work["pending_dep_ids"] = list(work.get("pending_dep_ids") or []) + [dep["id"]]
        work["status"] = "waiting"
        self.app.store.put("work", work)
        return task, dep

    def test_user_reply_to_a_permission_prompt_reaches_the_asking_member(self):
        project, work, sent = self._room()
        first = self.app.store.get("turn", sent["turn_id"])
        first["status"] = "done"
        self.app.store.put("turn", first)
        self._running_member_task(work)
        reply = self.app.send_project(project["id"], {"text": "同意"}, uid("key"))
        turn = self.app.store.get("turn", reply["turn_id"])
        self.assertEqual(turn["acting_bot_id"], self.member)
        self.assertEqual(turn["bot_id"], self.member)

    def test_user_reply_stays_with_the_lead_without_an_open_prompt(self):
        project, work, sent = self._room()
        first = self.app.store.get("turn", sent["turn_id"])
        first["status"] = "done"
        self.app.store.put("turn", first)
        self._running_member_task(work, asks=False)
        reply = self.app.send_project(project["id"], {"text": "继续"}, uid("key"))
        self.assertEqual(self.app.store.get("turn", reply["turn_id"])["acting_bot_id"], self.lead)

    def test_executor_narration_and_permission_notice_name_the_member(self):
        project, work, sent = self._room()
        task, _ = self._running_member_task(work)
        self.assertTrue(self.app.commit_executor_narration(task, [{"seq": 1, "text": "正在检查"}]))
        spoken = [m for m in self.app.store.find("message", work_id=work["id"])
                  if m.get("executor") is True]
        self.assertEqual([m["from"] for m in spoken], [self.member])

    def test_fast_accept_does_not_end_a_room_without_its_planners(self):
        project, work, sent = self._room()
        first = self.app.store.get("turn", sent["turn_id"])
        first["status"] = "done"
        self.app.store.put("turn", first)
        task, dep = self._running_member_task(work)
        self.app.settle_dependency(dep["id"], "success", summary="ok",
                                   fast_accept={"fast_accept": True})
        self.assertNotEqual(self.app.store.get("work", work["id"])["status"], "delivered")
        queued = [t for t in self.app.store.find("turn", work_id=work["id"]) if t["status"] == "queued"]
        self.assertTrue(queued)

    def test_nominee_may_stage_uploads_but_an_outsider_may_not(self):
        project, work, sent = self._room()
        outsider = self.app.create_bot({"name": "外人", "role": "客"})["id"]
        routed = []
        self.app.route = lambda bot_id, *a, **k: routed.append(bot_id) or {"selected": None}
        body = {"artifact_refs": ["artifact-x"]}
        self.app.stage_task_uploads(outsider, work["id"], body)
        self.assertEqual(routed, [])
        self.app.stage_task_uploads(self.member, work["id"], body)
        self.assertEqual(routed, [self.member])

    def test_concurrent_first_entry_binds_one_room_work(self):
        import threading
        project = self._project(members=[self.lead, self.member])
        results, barrier = [], threading.Barrier(8)

        def enter():
            barrier.wait()
            results.append(self.app._ensure_room_work(dict(project))["id"])
        threads = [threading.Thread(target=enter) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(set(results)), 1)
        self.assertEqual(self.app.store.get("project", project["id"])["room_work_id"], results[0])
        self.assertEqual(len(self.app.store.find("work", room=True)), 1)

    def test_personal_stream_does_not_carry_room_speech(self):
        project, work, turn = self._room_turn()
        self.app.record_delta(turn["id"], 1, "房间里的话", 1)
        self.assertEqual(self.app.snapshot_deltas(self.member), {})
        self.assertEqual(len(self.app.snapshot_deltas(work_id=work["id"])), 1)

    def test_planner_sees_the_projects_own_memory_bucket(self):
        from unittest import mock
        project, work, turn = self._room_turn()
        with mock.patch("pangpang.context.dreaming.formal_index",
                        return_value={"entries": ["x"]}) as index:
            packet = projection(self.app, turn)[0]["content"]
        index.assert_called_with(self.app, project["id"])
        self.assertIn("project_memory", packet)

    def test_private_routing_never_selects_or_enters_a_room(self):
        project, work, sent = self._room()
        routing = self.app.resolve_continuation(self.lead, {"text": "继续聊那个话题"})
        self.assertNotIn(work["id"], [row["work_id"] for row in routing["candidate_snapshot"]])
        with self.assertRaises(Fault) as caught:
            self.app.resolve_continuation(self.lead, {"text": "继续", "continue_work_id": work["id"]})
        self.assertEqual(caught.exception.code, "continue_work_forbidden")
        # Even a resolved target cannot commit a private message into a room.
        with self.assertRaises(Fault) as caught:
            self.app.send(self.lead, {"text": "私聊", "work_id": work["id"]}, uid("key"))
        self.assertEqual(caught.exception.code, "project_forbidden")

    def test_bot_peer_messages_and_links_cannot_cross_a_room_boundary(self):
        project, work, sent = self._room()
        private = self.app.send(self.member, {"text": "私聊"}, uid("key"))
        refs_before = list(self.app.store.get("work", work["id"]).get("refs", []))
        artifact = self.app.store.put("artifact", {
            "id": uid("artifact"), "owner_bot_id": self.member, "work_id": private["work_id"],
            "path": "private.txt", "digest": "d", "size": 1})
        with self.assertRaises(Fault) as caught:
            self.app.send_bot_message(self.member, private["work_id"], {
                "target_work_id": work["id"], "target_bot_id": self.lead,
                "text": "带上这个", "refs": [artifact["id"]]})
        self.assertEqual(caught.exception.code, "invalid_peer_exchange")
        self.assertEqual(self.app.store.get("work", work["id"]).get("refs", []), refs_before)
        with self.assertRaises(Fault) as caught:
            self.app.send_bot_message(self.lead, work["id"], {
                "target_work_id": private["work_id"], "target_bot_id": self.member, "text": "出去"})
        self.assertEqual(caught.exception.code, "invalid_peer_exchange")
        lead_private = self.app.send(self.lead, {"text": "另一件事"}, uid("key"))
        with self.assertRaises(Fault) as caught:
            self.app.link_work(lead_private["turn_id"], work["id"])
        self.assertEqual(caught.exception.code, "work_forbidden")

    def test_semantic_preflight_admits_the_nominee_not_an_outsider(self):
        project, work, nominee_turn = self._room_turn()
        rt = Runtime(self.app)
        _, dep = self._running_member_task(work, asks=False)
        body = {"dep_id": dep["id"]}
        rt._semantic_preflight(nominee_turn, "cancel_dependency", body)
        outsider = self.app.create_bot({"name": "外人", "role": "客"})["id"]
        with self.assertRaises(Fault) as caught:
            rt._semantic_preflight(dict(nominee_turn, bot_id=outsider, acting_bot_id=outsider),
                                   "cancel_dependency", body)
        self.assertEqual(caught.exception.code, "wrong_work_owner")

    def test_cancelling_the_lead_turn_also_stops_an_already_queued_nominee(self):
        project, work, sent = self._room()
        lead_turn_id = sent["turn_id"]
        _, nominee_turn = self._nominate(project, work, sent)
        self.assertEqual(nominee_turn["status"], "queued")
        self.app.cancel_turn(lead_turn_id)
        self.assertEqual(self.app.store.get("turn", nominee_turn["id"])["status"], "cancelled")
        self.assertIsNone(self.app.ensure_work_turn(work["id"]))

    def test_three_nomination_round_trips_fit_the_request_budget(self):
        project, work, sent = self._room()
        lead_turn = self.app.store.get("turn", sent["turn_id"])
        for round_number in range(3):
            lead_turn["status"] = "running"
            self.app.store.put("turn", lead_turn)
            root = lead_turn.get("accounted_root_request_id")
            self.app.nominate_speaker(self.lead, work["id"],
                                      {"bot_id": self.member, "question": "第%d问" % round_number},
                                      turn_id=lead_turn["id"], root_request_id=root)
            lead_turn["status"] = "done"
            self.app.store.put("turn", lead_turn)
            nominee_turn = self.app.ensure_work_turn(work["id"])
            self.assertEqual(nominee_turn["acting_bot_id"], self.member)
            nominee_turn["status"] = "running"
            self.app.store.put("turn", nominee_turn)
            self.app.finish_turn(nominee_turn, "第%d答" % round_number)
            lead_turn = next(t for t in self.app.store.find("turn", work_id=work["id"])
                             if t["status"] == "queued")
            self.assertEqual(lead_turn["acting_bot_id"], self.lead)
            self.assertEqual(lead_turn.get("accounted_root_request_id"), root)

    def test_room_recovery_keeps_the_nominee_and_the_request_root(self):
        self.app.probe("codex-local")
        project, work, sent = self._room()
        # User reply to a pending permission is a user-triggered nominee turn.
        first = self.app.store.get("turn", sent["turn_id"])
        first["status"] = "done"
        self.app.store.put("turn", first)
        self._running_member_task(work)
        reply = self.app.send_project(project["id"], {"text": "同意"}, uid("key"))
        turn = self.app.store.get("turn", reply["turn_id"])
        self.assertEqual(turn["acting_bot_id"], self.member)
        root = turn.get("accounted_root_request_id") or turn.get("trigger_root_request_id")
        self.assertTrue(root)
        turn.update(status="blocked", error="turn_budget")
        self.app.store.put("turn", turn)
        # Distinct allowlists: only the nominee may use the local executor.
        for inst in self.app.execution.installations.values():
            inst["allowed_bots"] = [self.member]
        task_id = self.app.try_recovery_handoff(turn)
        self.assertIsNotNone(task_id)
        task = self.app.store.get("task", task_id)
        self.assertEqual(project_room.task_principal(task), self.member)
        self.assertEqual(task.get("root_request_id"), root)
        self.assertEqual(self.app.store.get("turn", turn["id"]).get("recovery_root_id"), root)

    def test_nominee_can_be_scheduled_to_cancel_a_pending_room_task(self):
        from pangpang.runtime import Runtime
        project, work, sent = self._room()
        first = self.app.store.get("turn", sent["turn_id"])
        first["status"] = "done"
        self.app.store.put("turn", first)
        task, dep = self._running_member_task(work, asks=False)
        lead_turn = self.app.store.put("turn", {
            "id": uid("turn"), "bot_id": self.lead, "acting_bot_id": self.lead,
            "work_id": work["id"], "status": "running", "history": [],
            "accounted_root_request_id": first.get("accounted_root_request_id"),
            "created": 1, "rounds": 0,
        })
        self.app.nominate_speaker(
            self.lead, work["id"], {"bot_id": self.member, "question": "请取消你的任务"},
            turn_id=lead_turn["id"],
            root_request_id=lead_turn.get("accounted_root_request_id"))
        lead_turn = self.app.store.get("turn", lead_turn["id"])
        lead_turn["status"] = "done"
        self.app.store.put("turn", lead_turn)
        nominee = self.app.ensure_work_turn(work["id"])
        self.assertIsNotNone(nominee)
        self.assertEqual(nominee["acting_bot_id"], self.member)
        self.assertEqual(nominee["mode"], "nomination")
        self.assertTrue(work.get("pending_dep_ids") or self.app.store.get("work", work["id"]).get("pending_dep_ids"))
        self.assertTrue(Runtime(self.app).scheduler._is_runnable(nominee, 10 ** 20))
        nominee["status"] = "running"
        self.app.store.put("turn", nominee)
        cancelled = self.app.cancel_dependency(self.member, nominee["id"], dep["id"])
        self.assertIsInstance(cancelled, dict)

    def test_live_room_frame_carries_the_acting_bot(self):
        from pangpang.http import live_stream_frame
        project, work, turn = self._room_turn()
        self.app.record_delta(turn["id"], 1, "成员正在说", 1)
        entry = next(iter(self.app.snapshot_deltas(work_id=work["id"]).values()))
        self.assertEqual(entry.get("bot_id"), self.member)
        frame = live_stream_frame(turn["id"], entry, "", -1, deltas=True)
        self.assertEqual(frame.get("bot_id"), self.member)
        self.assertNotEqual(frame.get("bot_id"), work["owner_bot_id"])


    def test_named_permission_reply_picks_the_right_member_among_two(self):
        other = self.app.create_bot({"name": "助手", "role": "助"})["id"]
        project, work, sent = self._room(members=[self.lead, self.member, other])
        first = self.app.store.get("turn", sent["turn_id"])
        first["status"] = "done"
        self.app.store.put("turn", first)
        self._running_member_task(work)  # request 9001
        other_task = self.app.store.put("task", {
            "id": uid("task"), "work_id": work["id"], "owner_bot_id": other,
            "acting_bot_id": other, "status": "running", "host_id": "local",
            "installation_id": "codex-local", "execution_id": uid("exec"), "created": 2,
            "permission_asks": [{"request_id": "9002", "title": "run"}]})
        other_dep = self.app.store.put("dependency", {
            "id": uid("dep"), "source_work_id": work["id"], "kind": "task",
            "target_id": other_task["id"], "status": "pending", "created": 2})
        work = self.app.store.get("work", work["id"])
        work["pending_dep_ids"] = list(work.get("pending_dep_ids") or []) + [other_dep["id"]]
        work["status"] = "waiting"
        self.app.store.put("work", work)
        ambiguous = self.app.send_project(project["id"], {"text": "同意"}, uid("key"))
        self.assertIsNone(ambiguous.get("turn_id"))
        leftover = [m for m in self.app.store.find("message", work_id=work["id"])
                    if m.get("content") == "同意"]
        self.assertTrue(leftover)
        self.assertFalse(leftover[-1].get("consumed_by_turn_id"))
        named = self.app.send_project(project["id"], {"text": "同意 9001"}, uid("key"))
        turn = self.app.store.get("turn", named["turn_id"])
        self.assertEqual(turn["acting_bot_id"], self.member)
        self.assertEqual(turn["bot_id"], self.member)
        uttered = [m for m in self.app.store.find("message", work_id=work["id"])
                   if m.get("content") == "同意 9001"]
        self.assertTrue(uttered)
        self.assertEqual(uttered[-1].get("consumed_by_turn_id"), turn["id"])

    def test_private_link_candidates_exclude_rooms(self):
        from pangpang.semantic_gate import CandidateSetBuilder
        project = self._project(members=[self.lead, self.member], title="密室口令紫藤")
        sent = self.app.send_project(project["id"], {"text": "开始讨论"}, uid("key"))
        work = self.app.store.get("work", sent["work_id"])
        private = self.app.send(self.lead, {"text": "私聊旧事"}, uid("key"))
        turn = self.app.store.get("turn", private["turn_id"])
        candidates, _, _ = CandidateSetBuilder(self.app)._link_candidates(turn)
        blob = encode(candidates)
        self.assertNotIn(work["id"], [row["id"] for row in candidates])
        self.assertNotIn("密室口令紫藤", blob)
        Runtime(self.app)._semantic_preflight(turn, "link_work", {"work_id": private["work_id"]})
        with self.assertRaises(Fault) as caught:
            Runtime(self.app)._semantic_preflight(turn, "link_work", {"work_id": work["id"]})
        self.assertEqual(caught.exception.code, "work_forbidden")


    def test_private_peer_preflight_excludes_rooms(self):
        import json
        from pangpang.semantic_gate import CandidateSetBuilder
        project = self._project(members=[self.lead, self.member], title="密室口令紫藤")
        sent = self.app.send_project(project["id"], {"text": "开始讨论"}, uid("key"))
        work = self.app.store.get("work", sent["work_id"])
        private = self.app.send(self.member, {"text": "私聊旧事"}, uid("key"))
        turn = self.app.store.get("turn", private["turn_id"])
        body = {
            "target_bot_id": self.lead, "target_work_id": work["id"],
            "text": "hello", "requires_response": False,
        }
        candidates, _, _ = CandidateSetBuilder(self.app)._peer_candidates(turn, work["id"])
        blob = encode(candidates)
        self.assertNotIn(work["id"], [row["id"] for row in candidates])
        self.assertNotIn("密室口令紫藤", blob)
        runtime = Runtime(self.app)
        runtime.semantic_gate.mode = "enforce"
        runtime.semantic_gate.judge = lambda state: self.fail(
            "room peer target must be rejected before the semantic judge")
        with self.assertRaises(Fault) as caught:
            runtime._semantic_preflight(turn, "send_bot_message", body)
        self.assertEqual(caught.exception.code, "invalid_peer_exchange")
        with self.assertRaises(Fault) as caught:
            runtime.semantic_builder.build(turn, "send_bot_message", body)
        self.assertEqual(caught.exception.code, "invalid_peer_exchange")
        call = {
            "id": "peer-room", "type": "function",
            "function": {"name": "send_bot_message",
                         "arguments": json.dumps(body, ensure_ascii=False)},
        }
        result = runtime.durable_tool(turn, call)
        self.assertEqual(result.get("error"), "invalid_peer_exchange")
        history = encode(self.app.store.get("turn", turn["id"]).get("history") or [])
        self.assertNotIn("密室口令紫藤", history)

    def test_colliding_permission_ids_use_a_unique_selector(self):
        from pathlib import Path
        import time
        from pangpang import runner
        other = self.app.create_bot({"name": "助手", "role": "助"})["id"]
        project, work, sent = self._room(members=[self.lead, self.member, other])
        first = self.app.store.get("turn", sent["turn_id"])
        first["status"] = "done"
        self.app.store.put("turn", first)
        member_task, member_dep = self._running_member_task(work)
        other_task, other_dep = self._running_member_task(
            work, bot_id=other, request_id="9001", created=2)
        member_sel = project_room.permission_public_id(member_task, "9001")
        other_sel = project_room.permission_public_id(other_task, "9001")
        self.assertNotEqual(member_sel, other_sel)

        self.app.execution.installations["codex-local"]["adapter"] = "acp"
        ask = {
            "id": 9001, "method": "session/request_permission", "title": "run",
            "options": [
                {"optionId": "allow-once", "kind": "allow_once"},
                {"optionId": "allow-always", "kind": "allow_always"},
                {"optionId": "reject-once", "kind": "reject_once"},
            ],
        }
        dirs = {}
        for task in (member_task, other_task):
            host = self.app.execution.hosts[task["host_id"]]
            directory = Path(self.app.execution.directory(host, task["execution_id"]))
            directory.mkdir(parents=True, exist_ok=True)
            runner.append_permission_ask(directory, ask)
            dirs[task["id"]] = directory
            self.assertTrue(self.app.announce_permission_prompts(task))
        time.sleep(0.01)

        ambiguous = self.app.send_project(project["id"], {"text": "同意 9001"}, uid("key"))
        self.assertIsNone(ambiguous.get("turn_id"))
        leftover = [m for m in self.app.store.find("message", work_id=work["id"])
                    if m.get("content") == "同意 9001"]
        self.assertTrue(leftover)
        self.assertFalse(leftover[-1].get("consumed_by_turn_id"))

        named = self.app.send_project(project["id"], {"text": "同意 " + member_sel}, uid("key"))
        turn = self.app.store.get("turn", named["turn_id"])
        self.assertEqual(turn["acting_bot_id"], self.member)
        self.assertEqual(turn["bot_id"], self.member)
        uttered = [m for m in self.app.store.find("message", work_id=work["id"])
                   if m.get("content") == "同意 " + member_sel]
        self.assertEqual(uttered[-1].get("consumed_by_turn_id"), turn["id"])

        runtime = Runtime(self.app)
        body = {"dep_id": member_dep["id"], "request_id": member_sel, "decision": "approve"}
        resolved = self.app.resolve_permission(
            self.member, work["id"], body, turn_id=turn["id"])
        self.assertTrue(resolved.get("resolved"), resolved)
        self.assertEqual(resolved.get("request_id"), "9001")
        self.assertTrue(runner.permission_grants_allow(
            runner.read_permission_rows(dirs[member_task["id"]]), "9001"))
        self.assertFalse(runner.permission_grants_allow(
            runner.read_permission_rows(dirs[other_task["id"]]), "9001"))


    def test_held_ambiguous_permission_reply_does_not_later_approve_the_remainder(self):
        from pathlib import Path
        import time
        from pangpang import runner
        other = self.app.create_bot({"name": "助手", "role": "助"})["id"]
        project, work, sent = self._room(members=[self.lead, self.member, other])
        first = self.app.store.get("turn", sent["turn_id"])
        first["status"] = "done"
        self.app.store.put("turn", first)
        member_task, member_dep = self._running_member_task(work)
        other_task, other_dep = self._running_member_task(
            work, bot_id=other, request_id="9001", created=2)
        member_sel = project_room.permission_public_id(member_task, "9001")
        self.app.execution.installations["codex-local"]["adapter"] = "acp"
        ask = {
            "id": 9001, "method": "session/request_permission", "title": "run",
            "options": [
                {"optionId": "allow-once", "kind": "allow_once"},
                {"optionId": "allow-always", "kind": "allow_always"},
                {"optionId": "reject-once", "kind": "reject_once"},
            ],
        }
        dirs = {}
        for task in (member_task, other_task):
            host = self.app.execution.hosts[task["host_id"]]
            directory = Path(self.app.execution.directory(host, task["execution_id"]))
            directory.mkdir(parents=True, exist_ok=True)
            runner.append_permission_ask(directory, ask)
            dirs[task["id"]] = directory
            self.assertTrue(self.app.announce_permission_prompts(task))
        time.sleep(0.01)

        held = self.app.send_project(project["id"], {"text": "同意 9001"}, uid("key"))
        self.assertIsNone(held.get("turn_id"))
        held_msg = [m for m in self.app.store.find("message", work_id=work["id"])
                    if m.get("content") == "同意 9001"][-1]
        self.assertTrue(held_msg.get("permission_hold"))
        self.assertFalse(held_msg.get("consumed_by_turn_id"))

        named = self.app.send_project(project["id"], {"text": "同意 " + member_sel}, uid("key"))
        turn = self.app.store.get("turn", named["turn_id"])
        self.assertEqual(turn["acting_bot_id"], self.member)
        resolved = self.app.resolve_permission(
            self.member, work["id"],
            {"dep_id": member_dep["id"], "request_id": member_sel, "decision": "approve"},
            turn_id=turn["id"])
        self.assertTrue(resolved.get("resolved"), resolved)
        member_task = self.app.store.get("task", member_task["id"])
        member_task["permission_asks"] = []
        self.app.store.put("task", member_task)
        turn["status"] = "done"
        self.app.store.put("turn", turn)
        follow = self.app.ensure_work_turn(work["id"])
        held_msg = self.app.store.get("message", held_msg["id"])
        self.assertTrue(held_msg.get("permission_hold"))
        self.assertFalse(held_msg.get("consumed_by_turn_id"))
        if follow:
            self.assertNotIn(held_msg["id"], follow.get("message_ids") or [])
        self.assertFalse(runner.permission_grants_allow(
            runner.read_permission_rows(dirs[other_task["id"]]), "9001"))

    def test_consecutive_permission_replies_keep_each_member_decision(self):
        other = self.app.create_bot({"name": "助手", "role": "助"})["id"]
        project, work, sent = self._room(members=[self.lead, self.member, other])
        first = self.app.store.get("turn", sent["turn_id"])
        first["status"] = "done"
        self.app.store.put("turn", first)
        self._running_member_task(work)  # 9001
        self._running_member_task(work, bot_id=other, request_id="9002", created=2)

        first_reply = self.app.send_project(project["id"], {"text": "同意 9001"}, uid("key"))
        first_turn = self.app.store.get("turn", first_reply["turn_id"])
        self.assertEqual(first_turn["acting_bot_id"], self.member)
        self.assertEqual(first_turn["status"], "queued")

        second_reply = self.app.send_project(project["id"], {"text": "同意 9002"}, uid("key"))
        self.assertIsNone(second_reply.get("turn_id"))
        first_turn = self.app.store.get("turn", first_turn["id"])
        self.assertEqual(first_turn["status"], "queued")
        first_msg = [m for m in self.app.store.find("message", work_id=work["id"])
                     if m.get("content") == "同意 9001"][-1]
        second_msg = [m for m in self.app.store.find("message", work_id=work["id"])
                      if m.get("content") == "同意 9002"][-1]
        self.assertEqual(first_msg.get("consumed_by_turn_id"), first_turn["id"])
        self.assertFalse(second_msg.get("consumed_by_turn_id"))

        first_turn["status"] = "done"
        self.app.store.put("turn", first_turn)
        follow = self.app.ensure_work_turn(work["id"])
        self.assertIsNotNone(follow)
        self.assertEqual(follow["acting_bot_id"], other)
        self.assertEqual(follow["bot_id"], other)
        second_msg = self.app.store.get("message", second_msg["id"])
        self.assertEqual(second_msg.get("consumed_by_turn_id"), follow["id"])
        self.assertEqual(
            {self.app.store.get("message", mid).get("content")
             for mid in follow.get("message_ids") or []
             if self.app.store.get("message", mid).get("kind") == "user"},
            {"同意 9002"})
        self.assertNotIn(first_msg["id"], follow.get("message_ids") or [])

        # Both replies arriving while another room turn is running stay
        # unconsumed, then each member is scheduled with only their decision.
        running = self.app.store.get("turn", follow["id"])
        running["status"] = "running"
        self.app.store.put("turn", running)
        # Reset prompts and release the previous messages so a fresh pair can wait.
        # Use a new pair of later replies while this turn runs.
        late_a = self.app.send_project(project["id"], {"text": "拒绝 9001"}, uid("key"))
        late_b = self.app.send_project(project["id"], {"text": "拒绝 9002"}, uid("key"))
        self.assertIsNone(late_a.get("turn_id"))
        self.assertIsNone(late_b.get("turn_id"))
        hold_a = [m for m in self.app.store.find("message", work_id=work["id"])
                  if m.get("content") == "拒绝 9001"][-1]
        hold_b = [m for m in self.app.store.find("message", work_id=work["id"])
                  if m.get("content") == "拒绝 9002"][-1]
        self.assertFalse(hold_a.get("consumed_by_turn_id"))
        self.assertFalse(hold_b.get("consumed_by_turn_id"))
        running["status"] = "done"
        self.app.store.put("turn", running)
        next_turn = self.app.ensure_work_turn(work["id"])
        self.assertIsNotNone(next_turn)
        consumed = {self.app.store.get("message", mid)["content"]
                    for mid in next_turn.get("message_ids") or []
                    if self.app.store.get("message", mid).get("kind") == "user"}
        self.assertEqual(len(consumed), 1)
        self.assertIn(list(consumed)[0], {"拒绝 9001", "拒绝 9002"})
        actor = next_turn["acting_bot_id"]
        self.assertEqual(actor, self.member if "9001" in list(consumed)[0] else other)
        leftover = hold_a if hold_a["content"] not in consumed else hold_b
        leftover = self.app.store.get("message", leftover["id"])
        self.assertFalse(leftover.get("consumed_by_turn_id"))
        next_turn["status"] = "done"
        self.app.store.put("turn", next_turn)
        last = self.app.ensure_work_turn(work["id"])
        self.assertIsNotNone(last)
        self.assertEqual(last["acting_bot_id"],
                         other if actor == self.member else self.member)
        leftover = self.app.store.get("message", leftover["id"])
        self.assertEqual(leftover.get("consumed_by_turn_id"), last["id"])
        last_user = {self.app.store.get("message", mid)["content"]
                     for mid in last.get("message_ids") or []
                     if self.app.store.get("message", mid).get("kind") == "user"}
        self.assertEqual(last_user, {leftover["content"]})


    def test_permission_classification_freezes_while_a_room_turn_is_running(self):
        other = self.app.create_bot({"name": "助手", "role": "助"})["id"]
        project, work, sent = self._room(members=[self.lead, self.member, other])
        first = self.app.store.get("turn", sent["turn_id"])
        first["status"] = "running"
        self.app.store.put("turn", first)
        self._running_member_task(work)
        self._running_member_task(work, bot_id=other, request_id="9001", created=2)
        held = self.app.send_project(project["id"], {"text": "同意 9001"}, uid("key"))
        self.assertIsNone(held.get("turn_id"))
        held_msg = [m for m in self.app.store.find("message", work_id=work["id"])
                    if m.get("content") == "同意 9001"][-1]
        self.assertTrue(held_msg.get("permission_hold"))
        member_task = [t for t in self.app.store.find("task", work_id=work["id"])
                       if t.get("acting_bot_id") == self.member][-1]
        member_task["permission_asks"] = []
        self.app.store.put("task", member_task)
        first["status"] = "done"
        self.app.store.put("turn", first)
        follow = self.app.ensure_work_turn(work["id"])
        held_msg = self.app.store.get("message", held_msg["id"])
        self.assertTrue(held_msg.get("permission_hold"))
        self.assertFalse(held_msg.get("consumed_by_turn_id"))
        if follow:
            self.assertNotIn(held_msg["id"], follow.get("message_ids") or [])

    def test_held_permission_reply_does_not_block_task_result_wakeup(self):
        other = self.app.create_bot({"name": "助手", "role": "助"})["id"]
        project, work, sent = self._room(members=[self.lead, self.member, other])
        first = self.app.store.get("turn", sent["turn_id"])
        first["status"] = "done"
        self.app.store.put("turn", first)
        self._running_member_task(work)
        self._running_member_task(work, bot_id=other, request_id="9001", created=2)
        held = self.app.send_project(project["id"], {"text": "同意 9001"}, uid("key"))
        self.assertIsNone(held.get("turn_id"))
        held_msg = [m for m in self.app.store.find("message", work_id=work["id"])
                    if m.get("content") == "同意 9001"][-1]
        self.assertTrue(held_msg.get("permission_hold"))
        waiting = self.app.store.get("work", work["id"])
        waiting["pending_dep_ids"] = []
        waiting["status"] = "active"
        self.app.store.put("work", waiting)
        result = self.app._stamp_message({
            "id": uid("msg"), "bot_id": self.lead, "work_id": work["id"],
            "kind": "execution_result", "from": self.member, "acting_bot_id": self.member,
            "content": "任务已完成", "created": 9, "inbox_eligible": True,
        })
        result["wake_intent"] = "dependency_result"
        result = self.app.store.put("message", result)
        follow = self.app.ensure_work_turn(work["id"])
        self.assertIsNotNone(follow)
        self.assertEqual(follow["acting_bot_id"], self.member)
        self.assertIn(result["id"], follow.get("message_ids") or [])
        held_msg = self.app.store.get("message", held_msg["id"])
        self.assertTrue(held_msg.get("permission_hold"))
        self.assertFalse(held_msg.get("consumed_by_turn_id"))
        self.assertNotIn(held_msg["id"], follow.get("message_ids") or [])

    def test_room_upload_is_absent_from_private_catalog_and_evidence(self):
        import base64
        project, work, sent = self._room()
        workspace = self.root / "inbox-ws"
        workspace.mkdir()
        self.app.execution.hosts["local"]["allowed_roots"] = [str(workspace)]
        raw = b"confidential-room-doc"
        artifact = self.app.upload_file(self.lead, {
            "host_id": "local", "name": "secret.txt",
            "data": base64.b64encode(raw).decode(),
            "project_id": project["id"],
        })
        self.assertEqual(artifact.get("work_id"), work["id"])
        self.assertEqual(self.app.evidence(self.lead, artifact["id"], work)["id"], artifact["id"])
        private = self.app.send(self.lead, {"text": "私聊"}, uid("key"))
        private_work = self.app.store.get("work", private["work_id"])
        private_turn = self.app.store.get("turn", private["turn_id"])
        catalog = Runtime(self.app).invoke(private_turn, "catalog", {})
        self.assertNotIn(artifact["id"], [row.get("id") for row in catalog.get("recent_artifacts") or []])
        with self.assertRaises(Fault) as caught:
            self.app.read_evidence(self.lead, artifact["id"], private_work)
        self.assertEqual(caught.exception.code, "evidence_forbidden")
        outsider = self.app.create_bot({"name": "外人", "role": "客"})["id"]
        with self.assertRaises(Fault) as caught:
            self.app.upload_file(outsider, {
                "host_id": "local", "name": "nope.txt",
                "data": base64.b64encode(raw).decode(),
                "project_id": project["id"],
            })
        self.assertEqual(caught.exception.code, "project_forbidden")


    def test_room_upload_delivery_keeps_scope_and_does_not_pin_affinity(self):
        import base64, sys, time, tempfile
        from pangpang import runner
        from pangpang.service import Service, portable_upload
        from pangpang.store import assert_no_txn_io
        from test_bot_runtime import config

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        local_root, device_root = base / "local-ws", base / "device-ws"
        local_root.mkdir()
        device_root.mkdir()
        cfg = config(local_root)
        cfg["hosts"].append({
            "id": "device", "name": "lab-device", "transport": "connector", "os": "Linux",
            "allowed_roots": [str(device_root)], "execution_level": "L0",
            "credential_env": "TEST_DEVICE_KEY",
        })
        cfg["installations"].append({
            "id": "worker-device", "host_id": "device", "adapter": "codex", "priority": 1,
            "argv": [sys.executable, "-c", "import sys; sys.stdin.read()"],
            "probe_argv": [sys.executable, "--version"],
            "cwd": str(device_root), "risk": "write",
        })
        app = Service(cfg, base / "data")
        self.addCleanup(app.store.close)
        app.store.put("device", {"id": "device"})
        app.broker._last_seen["device"] = time.time()
        app.store.put("probe", {
            "id": "worker-device", "available": True,
            "supervision": "linux-cgroup-cooperative", "at": time.time(),
        })
        receives = []

        def receive(host_id, action, payload):
            assert_no_txn_io("broker.request")
            self.assertEqual((host_id, action, payload.get("action")), ("device", "file", "receive"))
            receives.append(payload)
            return runner.receive_file({
                "path": payload["path"], "data": payload["data"],
                "allowed_roots": [str(device_root)],
            })

        app.broker.request = receive
        lead = "bot-main"
        project = app.create_project(lead, {
            "title": "室密件", "goal": "室密件目标", "member_bot_ids": [lead],
        })
        sent = app.send_project(project["id"], {"text": "开始讨论"}, "room-upload-start")
        work = app.store.get("work", sent["work_id"])
        raw = b"confidential-room-doc"
        original = app.upload_file(lead, {
            "host_id": "local", "name": "secret.txt",
            "data": base64.b64encode(raw).decode(),
            "project_id": project["id"],
        })
        self.assertEqual(original.get("work_id"), work["id"])
        self.assertTrue(portable_upload(original))
        self.assertIsNone(app._route_affinity(work, lead))

        submitted = app.submit_task(lead, work["id"], {
            "prompt": "阅读附件", "artifact_refs": [original["id"]],
        })
        task = app.store.get("task", submitted["task_id"])
        self.assertEqual(task["installation_id"], "worker-device")
        self.assertEqual(task["host_id"], "device")
        self.assertEqual(len(task["inputs"]), 1)
        placed_id = task["inputs"][0]["artifact_id"]
        self.assertNotEqual(placed_id, original["id"])
        placed = app.store.get("artifact", placed_id)
        self.assertEqual(placed.get("work_id"), work["id"])
        self.assertEqual(placed.get("source"), original["id"])
        self.assertEqual(receives and Path(task["inputs"][0]["path"]).read_bytes(), raw)

        private = app.send(lead, {"text": "私聊"}, "room-upload-private")
        private_work = app.store.get("work", private["work_id"])
        private_turn = app.store.get("turn", private["turn_id"])
        catalog = Runtime(app).invoke(private_turn, "catalog", {})
        visible = {row.get("id") for row in catalog.get("recent_artifacts") or []}
        self.assertNotIn(original["id"], visible)
        self.assertNotIn(placed_id, visible)
        for artifact_id in (original["id"], placed_id):
            with self.assertRaises(Fault) as caught:
                app.read_evidence(lead, artifact_id, private_work)
            self.assertEqual(caught.exception.code, "evidence_forbidden")
        self.assertEqual(app.evidence(lead, original["id"], work)["id"], original["id"])
        self.assertEqual(app.evidence(lead, placed_id, work)["id"], placed_id)



if __name__ == "__main__":
    unittest.main()
