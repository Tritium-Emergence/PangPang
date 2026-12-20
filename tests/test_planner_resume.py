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


def report(status="continue", message=PLAN["content"]):
    return call("report_outcome", status=status, message=message)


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

    def send(self, text="串联执行到结束", **extra):
        self.sent = self.app.send("bot-main", dict(text=text, **extra), "once")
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

    def test_question_wording_does_not_control_scheduling(self):
        cases = [
            ("任务为什么尚未启动？", "任务尚未启动，下一步需要你在面板上批准写入权限。"),
            ("帮我解释下一步怎么做", "下一步派发前，建议先确认素材路径。"),
            ("How do I run this later?", "Next, I will submit the form once you confirm the date."),
            ("接下来呢", "下一步我会派发吗？不需要，全部已完成。"),
            ("上次它说了什么", "上次的回复是 '尚未启动，下一步派发。'"),
            ("现在进度如何？", "【进行中】目前 A 已完成，B 正在执行器上运行。"),
            ("为什么停了？", "【受阻】执行器离线。你可以稍后重试。"),
        ]
        for i, (question, answer) in enumerate(cases):
            with self.subTest(question=question):
                sent = self.app.send("bot-main", {"text": question}, str(i))
                self.wid = sent["work_id"]
                reply = dict(DONE, content=answer)
                rt = Runtime(self.app, Script(reply, reply))
                rt.step()
                if self.queued():
                    rt.step()
                self.assertEqual(self.work()["status"], "delivered")
                self.assertEqual(len(self.app.store.find("turn", work_id=self.wid)), 1)
                self.assertFalse(self.queued())
                self.assertFalse([n for n in self.app.store.find("notification", work_id=self.wid)
                                  if n["kind"] == "blocked"])

    def test_clear_cannot_be_overruled_by_prose(self):
        self.send()
        Runtime(self.app, Script(self.check(next_actions=[]), dict(DONE, content="【受阻】这是旧状态。"))).step()
        self.assertEqual(self.work()["status"], "delivered")

    def test_review_can_commit_a_first_plan_once(self):
        self.send()
        rt = Runtime(self.app, Script(report(), self.plan(), PLAN, self.plan(), PLAN))
        rt.step()
        self.assertTrue(self.queued()[0]["verify_reply"])
        rt.step()
        self.assertEqual(len(self.queued()), 1)
        rt.step()
        self.assertEqual(self.work()["error"], "planner_no_progress")

    def test_paging_forward_counts_but_rereading_does_not(self):
        from base64 import b64encode
        ref = self.app.upload_file("bot-main", {"host_id": "local", "name": "source.txt",
                                    "data": b64encode(b"x" * 12002).decode()})["id"]
        self.send(refs=[ref])
        def page(n):
            return call("read_evidence", reference=ref, offset=n)
        rt = Runtime(self.app, Script(self.plan(), PLAN, page(0), PLAN, page(6000), PLAN, page(6000), PLAN))
        for _ in range(3):
            rt.step()
            self.assertEqual(len(self.queued()), 1)
        rt.step()
        self.assertEqual(self.work()["error"], "planner_no_progress")

    def test_optional_failed_transfer_does_not_cancel_other_work(self):
        self.send()
        rt = Runtime(self.app, Script(call("transfer_artifact", host_id="missing", artifact_ref="missing", purpose="optional"),
                                      self.plan(), PLAN))
        rt.step()
        self.assertEqual(len(self.queued()), 1)

    def test_only_structured_decision_changes_state_with_identical_text(self):
        for i, (reply, status) in enumerate(((PLAN, "delivered"), (report(), "active"),
                                             (report("blocked"), "blocked"))):
            with self.subTest(status=status):
                sent = self.app.send("bot-main", {"text": "review"}, str(i))
                self.wid = sent["work_id"]
                rt = Runtime(self.app, Script(reply, DONE))
                rt.step()
                self.assertEqual(self.work()["status"], status)
                messages = self.app.store.find("message", work_id=self.wid)
                self.assertEqual([m["content"] for m in messages if m["kind"] == "assistant"], [PLAN["content"]])
                if status == "active":
                    rt.step()
                    self.assertEqual(self.work()["status"], "delivered")
                self.assertFalse(self.queued())

    def test_last_round_status_quotation_and_json_are_data(self):
        self.app.config["turn_budget"] = 1
        for i, answer in enumerate(("【进行中】", "[Blocked] Example", "【受阻】", "[In progress]",
                                    '{"status":"continue","message":"example"}', 'Ready', PLAN["content"])):
            with self.subTest(answer=answer):
                sent = self.app.send("bot-main", {"text": "quote"}, str(i))
                self.wid = sent["work_id"]
                Runtime(self.app, Script(dict(DONE, content=answer))).step()
                self.assertEqual(self.work()["status"], "delivered")
                self.assertFalse(self.queued())

    def test_report_cannot_grant_or_be_batched_with_a_write(self):
        forged = report()
        forged["tool_calls"] += call("submit_task", prompt="not allowed")["tool_calls"]
        cases = [forged, report("complete"), report("continue", " "),
                 call("report_outcome", status="continue", message="x", grant_write=True)]
        for i, event in enumerate(cases):
            with self.subTest(i=i):
                sent = self.app.send("bot-main", {"text": "review"}, str(i))
                Runtime(self.app, Script(event)).step()
                t = self.app.store.get("turn", sent["turn_id"])
                self.assertNotIn("planner_outcome", t)
                self.assertNotEqual(self.app.store.get("work", sent["work_id"])["status"], "delivered")
                self.assertFalse(self.app.store.find("task"))
                self.assertFalse(self.queued())

    def test_outcome_normalized_before_recovery_cannot_replay_as_a_tool(self):
        self.send()
        rt = Runtime(self.app, Script())
        t = rt.scheduler.claim_one()
        t["history"] = [{"role": "user", "content": "review"}, rt.accept_reply(t, report())]
        self.app.store.put("turn", t)
        self.app.store.close()
        self.app = Service(self.cfg, self.data)
        review, = self.queued()
        self.assertTrue(review["verify_reply"])
        self.assertEqual(review["resume_from"], t["id"])
        self.assertFalse(self.app.store.find("task"))

    def test_off_cursor_and_other_work_evidence_cannot_keep_plan_alive(self):
        other = self.app.send("bot-main", {"text": "other"}, "other")
        Runtime(self.app, Script(DONE)).step()
        self.send()
        rt = Runtime(self.app, Script(self.plan(), PLAN, call("read_evidence", reference=other["message_id"]),
                                      call("read_evidence", reference=self.sent["message_id"], offset=1), PLAN))
        rt.step()
        rt.step()
        self.assertEqual(self.work()["error"], "planner_no_progress")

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
                return report()
            return call("submit_task", prompt="produce result", installation_id="codex-local")
        ep = Endpoint(reply)
        self.addCleanup(ep.close)
        self.app.config["models"][0]["endpoint"] = ep.url
        self.app.probe("codex-local")
        t = self.send(installation_id="codex-local")
        rt = Runtime(self.app)
        rt.step()
        self.assertEqual(self.app.store.get("turn", t["id"])["rounds"], 8)
        self.assertEqual([t["function"]["name"] for t in ep.received[7]["tools"]], ["report_outcome"])
        self.assertEqual(len(self.queued()), 1)
        rt.step()
        self.assertEqual(self.work()["status"], "waiting")
        self.assertEqual(self.app.store.count("task"), 1)
        self.assertEqual(len(ep.received), 9)

    def test_sixth_round_progress_without_checkpoint_dispatches_once(self):
        self.app.probe("codex-local")
        first = self.send()
        rt = Runtime(self.app, Script(call("catalog"), *[call("read_work", work_id=self.wid)] * 4,
                                      report(), call("submit_task", prompt="A", installation_id="codex-local")))
        rt.step()
        self.assertEqual(self.app.store.get("turn", first["id"])["rounds"], 6)
        self.assertEqual(self.work()["status"], "active")
        self.assertEqual(len(self.queued()), 1)
        rt.step()
        self.assertEqual(self.app.store.count("task"), 1)
        self.assertEqual(self.work()["status"], "waiting")

    def test_result_progress_without_checkpoint_dispatches_b(self):
        self.app.probe("codex-local")
        self.send(text="依次执行 A 和 B")
        rt = Runtime(self.app, Script(call("submit_task", installation_id="codex-local", prompt="A"),
            report(message="A 已完成，下一步我会派发 B。"),
            call("submit_task", installation_id="codex-local", prompt="B"), DONE))
        for _ in range(300):
            rt.step()
            if self.work()["status"] in ("delivered", "blocked", "failed"):
                break
            time.sleep(.03)
        tasks = sorted(self.app.store.find("task"), key=lambda t: t["created"])
        self.assertEqual([(t["user_prompt"], t["status"]) for t in tasks],
                         [("A", "succeeded"), ("B", "succeeded")])
        self.assertEqual(self.work()["status"], "delivered")

    def test_new_evidence_counts_once_even_after_restart(self):
        first = self.send()
        read = call("read_evidence", reference=first["message_id"])
        Runtime(self.app, Script(self.plan(), PLAN)).step()
        Runtime(self.app, Script(read, PLAN)).step()
        self.assertEqual(self.work()["status"], "active")
        self.assertEqual(len(self.queued()), 1)
        self.app.store.close()
        self.app = Service(self.cfg, self.data)
        Runtime(self.app, Script(read, PLAN)).step()
        self.assertEqual(self.work()["error"], "planner_no_progress")
        self.assertEqual(len(self.queued()), 0)

    def test_eighth_round_answer_with_catalog_and_summary(self):
        self.send(text="概括可用设备")
        Runtime(self.app, Script(call("catalog"), *[call("read_work", work_id=self.wid)] * 5,
            self.check(summary="设备列表"), DONE)).step()
        self.assertEqual(self.work()["status"], "delivered")
        self.assertFalse(self.queued())

    def test_eighth_round_answer_with_pinned_executor(self):
        self.send(text="列出此执行器支持的功能", installation_id="codex-local")
        Runtime(self.app, Script(call("catalog"), *[call("read_work", work_id=self.wid)] * 6, DONE)).step()
        self.assertEqual(self.work()["status"], "delivered")
        self.assertFalse(self.queued())

    def test_old_blocker_does_not_veto_fresh_plan(self):
        self.send()
        self.app.checkpoint_work("bot-main", self.wid, {"blocked_on": ["old"]}, "old")
        Runtime(self.app, Script(self.check(next_actions=["B"]), PLAN)).step()
        self.assertEqual(len(self.queued()), 1)
        self.assertFalse(self.work()["checkpoint"]["blocked_on"])

    def test_resolved_dispatch_failure_allows_direct_answer(self):
        self.send(text="回答问题即可")
        Runtime(self.app, Script(call("submit_task", prompt="run"), self.check(next_actions=[]), DONE)).step()
        self.assertEqual(self.work()["status"], "delivered")
        self.assertFalse(self.queued())

    def test_optional_copy_failure_does_not_block_answer(self):
        self.send(text="列举三种用法，附件可选")
        Runtime(self.app, Script(call("transfer_artifact", host_id="missing", artifact_ref="missing", purpose="optional"), DONE)).step()
        self.assertEqual(self.work()["status"], "delivered")
        self.assertFalse(self.queued())

    def test_blocker_and_dispatch_failure_notify_once(self):
        for i, event in enumerate((call("submit_task", prompt="run"), None)):
            sent = self.app.send("bot-main", {"text": "execute"}, str(i))
            self.wid = sent["work_id"]
            rt = Runtime(self.app, Script(event or self.check(blocked_on=["missing input"]), PLAN))
            rt.step()
            self.assertEqual(self.work()["status"], "blocked")
            self.app.finish_turn(self.app.store.get("turn", sent["turn_id"]), "duplicate")
            notes = self.app.store.find("notification", work_id=self.wid)
            self.assertEqual([note["kind"] for note in notes], ["blocked"])

    def test_quoted_plan_and_stale_actions_do_not_reactivate_work(self):
        self.send(text="引用这段旧回复")
        self.app.checkpoint_work("bot-main", self.wid, {"next_actions": ["historical"]}, "old")
        quote = dict(PLAN, content="原文是「尚未启动，下一步派发。」")
        Runtime(self.app, Script(self.check(summary="optional ideas"), quote)).step()
        self.assertEqual(self.work()["status"], "delivered")
        self.assertEqual(self.queued(), [])

    def test_own_progress_after_summary_verifies_request_without_reviving_old_actions(self):
        self.send()
        self.app.checkpoint_work("bot-main", self.wid, {"next_actions": ["historical"]}, "old")
        rt = Runtime(self.app, Script(self.check(summary="optional ideas"), report(), DONE))
        rt.step()
        review, = self.queued()
        self.assertTrue(review["verify_reply"])
        self.assertIsNone(self.app._latest_user_utterance(review))
        rt.step()
        self.assertEqual(self.work()["status"], "delivered")
        self.assertFalse(self.app.store.find("task"))

    def test_explicit_progress_and_blocked_without_business_tools(self):
        self.send()
        rt = Runtime(self.app, Script(report(message="Checking."), report("blocked", "缺少许可。")))
        rt.step()
        self.assertEqual(len(self.queued()), 1)
        rt.step()
        self.assertEqual(self.work()["error"], "planner_blocked")
        self.assertFalse(self.queued())
        self.assertEqual(self.app.store.count("notification"), 1)

    def test_clear_before_failure_cannot_mask_it(self):
        self.send()
        Runtime(self.app, Script(self.check(next_actions=[]), call("submit_task", prompt="A"), DONE)).step()
        self.assertEqual(self.work()["error"], "requested_executor_not_registered")

    def test_unconfirmed_transfer_cannot_be_cleared_by_answer(self):
        from unittest.mock import patch
        self.send()
        with patch.object(self.app, "transfer_artifact", return_value={"error": "transfer_unconfirmed"}):
            Runtime(self.app, Script(call("transfer_artifact", host_id="device", artifact_ref="a"),
                                      self.check(next_actions=[]), DONE)).step()
        self.assertEqual(self.work()["error"], "transfer_unconfirmed")
        self.assertFalse(self.queued())

    def test_same_turn_blocker_survives_new_steps(self):
        self.send()
        Runtime(self.app, Script(self.check(blocked_on=["approval"]), self.check(next_actions=["B"]), DONE)).step()
        self.assertEqual(self.work()["error"], "planner_blocked")
        self.assertFalse(self.queued())

    def test_own_progress_message_cannot_manufacture_new_evidence(self):
        self.send()
        Runtime(self.app, Script(self.plan(), PLAN)).step()
        resume, = self.queued()
        Runtime(self.app, Script(call("read_evidence", reference=resume["message_id"]), PLAN)).step()
        self.assertEqual(self.work()["error"], "planner_no_progress")

    def test_preparation_report_is_not_completion_without_checkpoint(self):
        self.send(text="把任务串联起来，一次性执行到结束")
        model = Script(report(message="参考材料已就绪。生成尚未启动。下一步按操作书完成测试。"))
        Runtime(self.app, model).step()
        review, = self.queued()
        self.assertTrue(review["verify_reply"])
        self.assertEqual(self.app.store.count("task"), 0)
        self.assertEqual(self.work()["status"], "active")

    def test_bad_copy_receipt_cannot_be_laundered_by_clear(self):
        from unittest.mock import patch
        self.send()
        with patch.object(self.app, "transfer_artifact", return_value={"error": "transfer_digest_mismatch"}):
            Runtime(self.app, Script(call("transfer_artifact", host_id="device", artifact_ref="a"),
                                      self.check(next_actions=[]), DONE)).step()
        self.assertEqual(self.work()["error"], "transfer_digest_mismatch")
        self.assertFalse(self.queued())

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
