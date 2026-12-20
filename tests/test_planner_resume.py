"""A progress reply must not settle an unfinished execution request."""
import copy
from base64 import b64decode
import sys
import tempfile
import time
import unittest
from pathlib import Path

from test_bot_runtime import call, config
from test_model_protocol import Endpoint
from pangpang.attention import project
from pangpang.runtime import Runtime
from pangpang.service import Service


class Script:
    def __init__(self, *steps):
        self.steps = iter(steps)
        self.inputs = []

    def complete(self, profile, messages, tools):
        self.inputs.append((messages, tools))
        message = copy.deepcopy(next(self.steps))
        for c in message.get("tool_calls", []):
            c["id"] += str(len(self.inputs))
        return message, {}


PLAN = {"role": "assistant", "content": "尚未启动，下一步派发。"}
DONE = {"role": "assistant", "content": "结果已核验。"}


class PlannerResumeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name) / "ws"
        self.ws.mkdir()
        self.cfg = config(self.ws)
        self.data = self.ws.parent / "data"
        self.app = Service(self.cfg, self.data)
        self.addCleanup(lambda: self.app.store.close())

    def send(self, **extra):
        self.sent = self.app.send("bot-main", dict(text="串联执行到结束", **extra), "once")
        self.wid = self.sent["work_id"]
        return self.app.store.get("turn", self.sent["turn_id"])

    def work(self):
        return self.app.store.get("work", self.wid)

    def queued(self):
        return self.app.store.find("turn", status="queued")

    def check(self, **fields):
        return call("checkpoint_work", work_id=self.wid, **fields)

    def plan(self):
        return self.check(next_actions=["派发"], blocked_on=[])

    def test_early_reply_is_progress_and_recovers_once_under_original_authority(self):
        t = self.send(installation_id="codex-local", host_id="local")
        t["authorization"]["grant_write"] = False
        t["route_quality"] = "default_continue"
        self.app.store.put("turn", t)
        rt = Runtime(self.app, Script(self.plan(), PLAN))
        rt.step()
        self.assertEqual(self.work()["status"], "active")
        self.assertEqual(self.app.store.find("notification"), [])
        self.assertEqual(self.app.store.find("experience"), [])
        resumed, = self.queued()
        for key in ("authorization", "route_quality", "trigger_root_request_id",
                    "accounted_root_request_id", "bot_id", "work_id"):
            self.assertEqual(resumed[key], t[key], key)
        progress = self.app.store.get("message", resumed["message_id"])
        self.assertTrue(progress["interim"])
        self.assertFalse(progress["inbox_eligible"])
        self.assertIsNone(self.app._latest_user_utterance(resumed))
        self.assertEqual(self.app.store.count("root_request"), 1)
        self.assertEqual(self.app.store.get("root_request", t["accounted_root_request_id"])["model_turn_count"], 2)
        self.app.finish_turn(t, "duplicate")
        self.app.store.close()
        self.app = Service(self.cfg, self.data)
        self.assertEqual([q["id"] for q in self.queued()], [resumed["id"]])
        Runtime(self.app, Script(PLAN)).step()
        self.assertEqual(self.work()["status"], "blocked")
        self.assertEqual(self.work()["error"], "planner_no_progress")
        self.assertEqual(self.queued(), [])
        states, _ = project([self.work()], self.app.store.find("turn"), [], [], [], [], [])
        self.assertEqual(states[self.wid], "blocked")

    def test_pi_forced_final_without_checkpoint_replans_executor_preparation(self):
        def reply(payload, n):
            if n <= 7:
                m = call("catalog") if n == 1 else call("read_work", work_id=self.wid)
                m["tool_calls"][0]["id"] += str(n)
                return m
            if n == 8:
                return PLAN
            return call("submit_task", prompt="produce result", installation_id="codex-local")
        ep = Endpoint(reply)
        self.addCleanup(ep.close)
        self.app.config["models"][0]["endpoint"] = ep.url
        self.app.probe("codex-local")
        t = self.send(installation_id="codex-local")
        rt = Runtime(self.app)
        rt.step()
        self.assertEqual(self.app.store.get("turn", t["id"])["rounds"], 8)
        self.assertFalse(ep.received[7].get("tools"))
        self.assertEqual(len(self.queued()), 1)
        rt.step()
        self.assertEqual(self.work()["status"], "waiting")
        self.assertEqual(self.app.store.count("task"), 1)
        self.assertEqual(len(ep.received), 9)

    def test_no_prose_trigger_or_stale_action_reactivation(self):
        self.send()
        self.app.checkpoint_work("bot-main", self.wid, {"next_actions": ["historical"]}, "old")
        Runtime(self.app, Script(self.check(summary="optional ideas"), PLAN)).step()
        self.assertEqual(self.work()["status"], "delivered")
        self.assertEqual(self.queued(), [])

    def test_cleared_plan_is_an_answer(self):
        self.send()
        Runtime(self.app, Script(self.plan(), self.check(next_actions=[]), DONE)).step()
        self.assertEqual(self.work()["status"], "delivered")
        self.assertEqual(self.queued(), [])

    def test_blocker_does_not_start_another_turn(self):
        self.send()
        Runtime(self.app, Script(self.check(next_actions=["render"], blocked_on=["permission"]), PLAN)).step()
        self.assertEqual(self.work()["error"], "planner_blocked")
        self.assertEqual(self.queued(), [])
        self.assertEqual(self.app.store.count("task"), 0)

    def test_barrier_and_root_cap_cannot_be_reset(self):
        t = self.send()
        self.app.checkpoint_work("bot-main", self.wid, {"next_actions": ["x"]}, t["message_id"])
        t["semantic_gate_barrier"] = True
        self.app.store.put("turn", t)
        self.app.finish_turn(t, "progress")
        self.assertEqual(self.work()["status"], "blocked")
        self.assertEqual(self.queued(), [])
        self.app.scheduler_config["max_model_turns_per_root"] = 1
        self.app.send("bot-main", {"text": "retry", "work_id": self.wid}, "again")
        Runtime(self.app, Script(self.plan(), PLAN)).step()
        self.assertEqual(self.work()["error"], "root_turn_budget")
        self.assertEqual(self.queued(), [])

    def test_new_instruction_supersedes_queued_resume(self):
        self.send()
        Runtime(self.app, Script(self.plan(), PLAN)).step()
        self.app.send("bot-main", {"work_id": self.wid, "text": "stop here"}, "stop")
        t, = self.queued()
        self.assertNotIn("resume_from", t)
        self.assertEqual(self.app._latest_user_utterance(t)["content"], "stop here")
        Runtime(self.app, Script(DONE)).step()
        self.assertEqual(self.work()["status"], "delivered")
        self.assertFalse(self.app.store.find("task"))

    def test_cancellation_before_resume(self):
        self.send()
        Runtime(self.app, Script(self.plan(), PLAN)).step()
        self.app.cancel_work(self.wid)
        Runtime(self.app, Script()).step()
        self.assertEqual(self.work()["status"], "cancelled")
        self.assertFalse(self.queued())
        self.assertFalse(self.app.store.find("task"))

    def test_child_cannot_report_success_for_a_plan_in_either_delivery_mode(self):
        for mode in ("return_to_sender", "deliver_to_user"):
            with self.subTest(mode=mode):
                bot = self.app.create_bot({"name": mode, "role": "editor"})
                parent = self.app.send("bot-main", {"text": "make a clip"}, mode)
                handoff = call("delegate", target_bot_id=bot["id"], goal="clip", request="make a clip",
                               acceptance=["playable"], mode=mode)
                Runtime(self.app, Script(handoff)).step()
                child, = self.queued()
                self.wid = child["work_id"]
                rt = Runtime(self.app, Script(self.plan(), PLAN, self.plan(), PLAN, DONE))
                rt.step()
                dep = self.app.store.find("dependency", target_id=self.wid)[0]
                self.assertEqual(dep["status"], "pending")
                self.assertEqual(self.app.store.get("work", parent["work_id"])["status"], "waiting")
                rt.step()
                self.assertEqual(self.work()["status"], "failed")
                self.assertEqual(self.app.store.get("dependency", dep["id"])["outcome"], "failed")
                self.assertEqual(self.queued()[0]["work_id"], parent["work_id"])
                rt.step()

    def test_inflight_join_and_fast_accept_must_not_close_an_open_plan(self):
        self.app.probe("codex-local")
        t = self.send()
        self.app.checkpoint_work("bot-main", self.wid, {"next_actions": ["A", "B"]}, t["message_id"])
        task = self.app.submit_task("bot-main", self.wid, {"prompt": "A"},
                                    root_request_id=t["accounted_root_request_id"])
        self.app.finish_turn(t, "running")
        self.assertFalse(self.queued())
        self.assertEqual(self.work()["status"], "waiting")
        self.app.settle_dependency(task["dependency_id"], "success", summary="A",
                                   fast_accept={"fast_accept": True})
        self.assertNotEqual(self.work()["status"], "delivered")
        self.assertEqual(len(self.queued()), 1)

    def test_hard_output_failure_wins(self):
        self.send()
        self.app.store.put("work", dict(self.work(), pending_required_outputs=["final.txt"]))
        Runtime(self.app, Script(self.plan(), PLAN)).step()
        self.assertEqual(self.work()["error"], "required_output_missing")
        self.assertFalse(self.queued())

    def test_one_user_two_executors_repair_and_verify_output(self):
        # Real local process and receipts. The second installation fails once.
        self.app.store.close()
        first = self.cfg["installations"][0]
        second = dict(first, id="editor", argv=[sys.executable, "-c",
            "import os,sys,pathlib;sys.stdin.read();p=pathlib.Path('attempt');"
            "first=not p.exists();p.touch();"
            "sys.exit(1) if first else (pathlib.Path(os.environ['XPP_OUTPUT_DIR'])/'final.txt').write_text('ok')"])
        self.cfg["installations"].append(second)
        self.data = self.ws.parent / "chain-data"
        self.app = Service(self.cfg, self.data)
        for inst in ("codex-local", "editor"):
            self.app.probe(inst)
        self.send()
        make = call("submit_task", installation_id="codex-local", prompt="phase A")
        edit = call("submit_task", installation_id="editor", prompt="phase B", required_outputs=["final.txt"])
        model = Script(self.plan(), PLAN, make, self.plan(), PLAN, edit, edit,
                       self.check(next_actions=[], completed=["A", "B"]), DONE)
        rt = Runtime(self.app, model)
        for _ in range(400):
            rt.step()
            if self.work()["status"] in ("delivered", "blocked", "failed"):
                break
            time.sleep(.03)
        tasks = sorted(self.app.store.find("task"), key=lambda t: t["created"])
        self.assertEqual([t["status"] for t in tasks], ["succeeded", "failed", "succeeded"])
        self.assertEqual([t["installation_id"] for t in tasks], ["codex-local", "editor", "editor"])
        self.assertEqual(len({t["root_request_id"] for t in tasks}), 1)
        self.assertEqual(self.work()["status"], "delivered")
        self.assertFalse(self.work().get("pending_required_outputs"))
        self.assertFalse(self.queued())
        self.assertEqual(sum(m["kind"] == "user" for m in self.app.store.find("message")), 1)
        artifact = self.app.store.get("artifact", tasks[-1]["artifact_refs"][0])
        self.assertEqual(b64decode(self.app.execution.read_artifact(artifact)["data"]), b"ok")

    def test_resume_can_only_create_awaiting_approval_with_frozen_read_only_grant(self):
        self.app.probe("codex-local")
        t = self.send()
        t["authorization"]["grant_write"] = False
        self.app.store.put("turn", t)
        rt = Runtime(self.app, Script(self.plan(), PLAN, call(
            "submit_task", installation_id="codex-local", prompt="write")))
        rt.step()
        rt.step()
        task, = self.app.store.find("task")
        self.assertEqual(task["status"], "awaiting_approval")
        self.assertEqual(self.work()["status"], "waiting")
        self.assertEqual(len(self.work()["pending_dep_ids"]), 1)
        self.assertFalse(self.queued())

    def test_user_racing_finish_owns_the_only_wake(self):
        self.send()
        rt = Runtime(self.app, Script())
        running = rt.scheduler.claim_one()
        self.app.checkpoint_work("bot-main", self.wid, {"next_actions": ["render"]}, running["message_id"])
        new = self.app.send("bot-main", {"text": "do not render", "work_id": self.wid}, "correction")
        self.app.finish_turn(running, "progress")
        queued, = self.queued()
        self.assertEqual(queued["message_ids"], [new["message_id"]])
        self.assertNotIn("resume_from", queued)

    def test_recover_interrupted_final_reply_then_dispatch_once(self):
        self.app.probe("codex-local")
        self.send()
        t = Runtime(self.app, Script()).scheduler.claim_one()
        self.app.checkpoint_work("bot-main", self.wid, {"next_actions": ["render"]}, t["message_id"])
        t["history"] = [{"role": "user", "content": "render"}, PLAN]
        self.app.store.put("turn", t)
        self.app.store.close()
        self.app = Service(self.cfg, self.data)
        self.assertEqual(len(self.queued()), 1)
        self.app.finish_turn(t, "replay")
        rt = Runtime(self.app, Script(call("submit_task", prompt="render", installation_id="codex-local")))
        rt.step()
        self.assertEqual(self.app.store.count("task"), 1)
        self.assertEqual(len(self.work()["pending_dep_ids"]), 1)
        self.assertFalse(self.queued())

    def test_rebind_yields_then_removes_only_the_redundant_link(self):
        self.send()
        Runtime(self.app, Script(DONE)).step()
        self.app.send("bot-main", {"text": "continue that work"}, "link")
        rt = Runtime(self.app, Script(call("link_work", work_id=self.wid)))
        rt.step()
        rebound, = self.queued()
        self.assertEqual(rebound["work_id"], self.wid)
        tools = {t["function"]["name"] for t in rt.tools_for(rebound)}
        self.assertNotIn("link_work", tools)
        self.assertIn("read_work", tools)
        self.assertIn("submit_task", tools)

    def test_missing_executor_is_visible_and_cannot_settle_success(self):
        self.send()
        Runtime(self.app, Script(call("submit_task", prompt="run"), PLAN)).step()
        self.assertEqual(self.work()["status"], "blocked")
        self.assertEqual(self.work()["error"], "requested_executor_not_registered")
        self.assertFalse(self.queued())
        self.assertFalse(self.app.store.find("task"))

    def test_parent_checkpoint_prevents_premature_direct_delivery(self):
        self.send()
        bot = self.app.create_bot({"name": "editor", "role": "edit"})
        delegate = call("delegate", target_bot_id=bot["id"], goal="A", request="answer A",
                        acceptance=["A"], mode="deliver_to_user")
        rt = Runtime(self.app, Script(self.check(next_actions=["B"]), delegate, DONE))
        rt.step()
        rt.step()
        q, = self.queued()
        self.assertEqual(q["work_id"], self.wid)
        self.assertNotEqual(self.work()["status"], "delivered")

    def test_after_result_final_round_keeps_the_rest_of_the_chain_alive(self):
        self.app.probe("codex-local")
        self.send()
        submit = call("submit_task", prompt="execute", installation_id="codex-local")
        rt = Runtime(self.app, Script(submit, *[call("read_work", work_id=self.wid)] * 6,
                                     self.plan(), PLAN, submit, DONE))
        for _ in range(300):
            rt.step()
            if self.work()["status"] in ("delivered", "blocked"):
                break
            time.sleep(.03)
        self.assertEqual(self.work()["status"], "delivered")
        self.assertEqual([t["status"] for t in self.app.store.find("task")], ["succeeded"] * 2)
        self.assertEqual(len(self.app.store.find("turn")), 4)

    def test_lookup_only_even_at_limit_does_not_schedule_writes(self):
        self.send()
        rt = Runtime(self.app, Script(call("catalog"), *[call("read_work", work_id=self.wid)] * 6, DONE))
        rt.step()
        self.assertFalse(self.queued())
        self.assertEqual(self.work()["status"], "delivered")
        self.assertFalse(self.app.store.find("task"))

    def test_weak_route_never_restarts_with_stronger_authority(self):
        t = self.send()
        self.app.checkpoint_work("bot-main", self.wid, {"next_actions": ["render"]}, t["message_id"])
        t["route_quality"] = "fallback"
        self.app.store.put("turn", t)
        self.app.finish_turn(t, "progress")
        self.assertEqual(self.work()["status"], "blocked")
        self.assertFalse(self.queued())

    def test_resumed_delegation_pins_bot_input_and_executor_until_verified_result(self):
        self.app.probe("codex-local")
        editor = self.app.create_bot({"name": "Editor", "role": "edit the selected draft"})
        self.app.create_bot({"name": "Reviewer", "role": "review only"})
        # Identical names, different bytes. Only the selected ref is delegated.
        draft, other = [self.app.upload_file("bot-main", {
            "host_id": "local", "name": "draft.txt", "data": data}) for data in ("QQ==", "Qg==")]
        root = self.send(refs=[draft["id"], other["id"]], host_id="local", installation_id="codex-local")
        handoff = call("delegate", target_bot_id=editor["id"], goal="Edit",
                       request="Produce result.txt", artifact_refs=[draft["id"]],
                       acceptance=["result.txt"], mode="return_to_sender")
        parent = Runtime(self.app, Script(self.plan(), PLAN, handoff))
        parent.step()
        parent.step()
        child, = self.queued()
        self.assertEqual(child["bot_id"], editor["id"])
        self.assertEqual(self.work()["status"], "waiting")
        model = Script(call("checkpoint_work", work_id=child["work_id"], next_actions=["edit"]),
                       PLAN, call("submit_task", prompt="edit", artifact_refs=[draft["id"]],
                                  outputs=["result.txt"]), DONE, DONE)
        rt = Runtime(self.app, model)
        rt.step()
        resumed, = self.queued()
        self.assertEqual(resumed["bot_id"], editor["id"])
        self.assertEqual(resumed["accounted_root_request_id"], root["accounted_root_request_id"])
        self.assertEqual(resumed["authorization"], root["authorization"])
        context = rt.context(resumed)[0]["content"]
        self.assertIn(draft["id"], context)
        self.assertNotIn(other["id"], context)
        for _ in range(300):
            rt.step()
            if self.work()["status"] == "delivered":
                break
            time.sleep(.03)
        task, = self.app.store.find("task")
        self.assertEqual(task["owner_bot_id"], editor["id"])
        self.assertEqual(task["installation_id"], "codex-local")
        self.assertEqual(task["host_id"], "local")
        self.assertEqual([item["artifact_id"] for item in task["inputs"]], [draft["id"]])
        self.assertEqual(task["status"], "succeeded")
        self.assertTrue(task["artifact_refs"])
        self.assertEqual(self.work()["status"], "delivered")
        self.assertFalse(self.queued())
