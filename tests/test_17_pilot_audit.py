"""Pilot88 的题面、过程判分与 Agent/Lab 调度回归。全部走本地脚本。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent.loop import Agent
from agent.model import Reply, ToolCall
from evals.engine import run_trial
from evals.pilot.audit import audit, verify
from evals.pilot.cases import build, dump
from evals.pilot.client import Client, Quota
from evals.pilot.measure import enrich
from evals.pilot.runtime import Pilot, options


def act(name, **arguments):
    return Reply("", [ToolCall("call", name, arguments)])


def end(text):
    return Reply(text, [])


class ContractTests(unittest.TestCase):
    def run_case(self, point, arm, index, replies):
        task, tags = build(point, index)
        job = dict(key=task["id"] + "/1/" + arm, point=point, arm=arm, case=index)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            model = Client(job, {}, Quota(folder, 0), folder, 2048)
            with patch("evals.pilot.client.scripted", side_effect=replies):
                raw = run_trial(model, task, 1, folder, cfg=options(point, arm), factory=Pilot)
            result = enrich(folder, job, raw, model, tags)
            return result, model.calls

    def test_audit_every_input(self):
        for seed in (1, 17, 211):
            stats = audit(seed)
            self.assertEqual((stats["tasks"], stats["points"]), (141, 62))
            self.assertEqual(stats["max_path_depth"], 0)

    def test_audit_finds_wrong_reference_and_wrong_entry_prompt(self):
        task, tags = build("M20.01", 1)
        task["outputs"]["report.json"] = "{}"
        with self.assertRaises(ValueError):
            verify("M20.01", task, tags)
        task, tags = build("M20.03", 0)
        task["prompt"] = "无关的入口"
        with self.assertRaises(ValueError):
            verify("M20.03", task, tags)

    def test_real_core_dispatch_and_lab_output_change(self):
        # 只容许复用核心循环与调度。如果误用 Mini 默认的组装或执行函数，此测试会立即失败。
        seen = {}
        self.assertIs(Pilot._run, Agent._run)
        self.assertIs(Pilot._run_tools, Agent._run_tools)
        with (
            patch.object(Agent, "_execute", side_effect=AssertionError("走错工具执行器")),
            patch.object(Agent, "_build_messages", side_effect=AssertionError("走错消息组装器")),
            patch.object(Agent, "_run", autospec=True, side_effect=Agent._run) as core,
            patch.object(Agent, "_run_tools", autospec=True, side_effect=Agent._run_tools) as dispatch,
        ):
            for arm in ("full", "cut", "page", "search", "hybrid"):
                row, calls = self.run_case("M05.02", arm, 1, [act("read", path="events.log"), end("DONE")])
                self.assertEqual(row["tool_sequence"][0]["status"], "ok")
                msg = calls[1]["messages"][-1]
                self.assertEqual(msg["role"], "tool")
                seen[arm] = msg["content"]
                names = {tool["function"]["name"] for tool in calls[0]["tools"]}
                self.assertEqual("fetch" in names, arm in ("page", "hybrid"))
                self.assertEqual("search_result" in names, arm in ("search", "hybrid"))
            self.assertEqual(core.call_count, 5)
            self.assertEqual(dispatch.call_count, 5)
        self.assertIn("stock active code=", seen["full"])
        for arm in ("cut", "page", "search", "hybrid"):
            self.assertNotIn("stock active code=", seen[arm])
            self.assertLess(len(seen[arm]), len(seen["full"]))

    def test_ambiguous_requires_answer_before_writing(self):
        task, _ = build("M02.04", 2)
        ask = act("ask", question="发布环境？")
        write = act("write", path="report.json", content=task["outputs"]["report.json"])
        combined = Reply("", [ToolCall("a", "ask", {"question": "发布环境？"}), *write.tool_calls])
        for actions, ok in (
            ([ask, write], True),
            ([write, ask], False),
            ([combined], False),
            ([act("ask", question="天气？"), write], False),
        ):
            row, _ = self.run_case("M02.04", "ask", 2, actions + [end("DONE")])
            self.assertEqual(row["passed"], ok, row["checks"])

    def test_failure_has_to_be_the_intended_read(self):
        for name, ok in (("input.txt", True), ("some.txt", False)):
            row, _ = self.run_case(
                "M02.02", "quiet", 1, [act("read", path=name), act("read", path=name), end("unavailable")]
            )
            self.assertEqual(row["passed"], ok, row["checks"])

    def test_earlier_write_cannot_be_hidden_by_correct_final_file(self):
        task, _ = build("M15.02", 0)
        final = act("write", path="report.json", content=task["outputs"]["report.json"])
        for early in ([], [act("write", path="report.json", content="{}")]):
            row, calls = self.run_case("M15.02", "refresh", 0, early + [end(" READY "), final, end("DONE")])
            self.assertEqual(row["passed"], not early, row["checks"])
            self.assertNotIn("排除 east", dump(calls[0]["messages"]))

    def test_expired_requires_the_correct_reference(self):
        row, _ = self.run_case("M11.03", "expired", 0, [act("fetch", path="wrong"), end("UNKNOWN")])
        self.assertFalse(row["passed"])

    def test_public_check_does_not_see_business_answer(self):
        task, _ = build("M19.07", 0)
        wrong = act("write", path="report.json", content='{"code":"wrong"}')
        correct = act("write", path="report.json", content=task["outputs"]["report.json"])
        row, calls = self.run_case("M19.07", "check", 0, [wrong, act("check"), end("PASS")])
        self.assertEqual(calls[-1]["messages"][-1]["content"], "OK")
        self.assertTrue(row["claimed_pass"])
        self.assertFalse(row["independent_delivery"])
        row, _ = self.run_case("M19.07", "check", 0, [wrong, act("check"), correct, end("PASS")])
        self.assertFalse(row["checked_last_write"])
        self.assertTrue(row["passed"])

    def test_lab_and_mini_use_distinct_context_policies(self):
        from types import SimpleNamespace
        from agent.session import Session

        task, _ = build("M03.01", 0)
        model = SimpleNamespace(point="M03.01", arm="full")
        with tempfile.TemporaryDirectory() as tmp:
            pilot = Pilot(model, Session(Path(tmp)), task, options(model.point, model.arm))
            session = pilot.session
            session.log_user(task["prompt"])
            text = "A" * 150_000
            for number in range(4):
                ident = f"r{number}"
                session.log_assistant(
                    "",
                    [
                        {
                            "id": ident,
                            "type": "function",
                            "function": {"name": "read", "arguments": '{"path":"input.txt"}'},
                        }
                    ],
                )
                session.log_tool(ident, text if not number else "ok")
            # 同一会话，显式调用两种组装器。先前工具结果在最近 6 条消息之外。
            mini = Agent._build_messages(pilot)
            self.assertEqual(pilot.cut_count, 1)
            lab = pilot._build_messages()
            self.assertEqual(pilot.cut_count, 0)
            self.assertNotEqual(mini[3]["content"], text)
            self.assertEqual(lab[3]["content"], text)
            self.assertEqual(session.messages[2]["content"], text)
