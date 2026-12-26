"""内核契约。无需模型服务，可用 unittest 或 pytest。"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import httpx

from agent.loop import Agent
from agent.model import ModelClient, Reply, ToolCall
from agent.policy import Policy
from agent.presets import workspace
from agent.session import Session
from agent.tools import ToolContext
from lab.options import resolve
from lab.runtime import Experiment


def read(key):
    return ToolCall(key, "read", {"path": "a.txt"})


class Script:
    model = "offline"

    def __init__(self, *calls):
        self.replies = iter([Reply("", list(calls)), Reply("done", [])])
        self.inputs = []

    def chat(self, messages, schema):
        self.inputs.append((messages, schema))
        return next(self.replies)


class CoreTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "a.txt"
        self.path.write_text("文" * 500, encoding="utf-8")
        self.session = Session(self.root)
        self.ctx = ToolContext(self.root, lambda _: False)

    def build(self, *calls, ui=None, preset="mini", **limits):
        return workspace(Script(*calls), self.session, Policy(), self.ctx, ui, preset=preset, **limits)

    def events(self, kind):
        records = map(json.loads, self.session.path.read_text(encoding="utf-8").splitlines())
        return [record for record in records if record.get("event") == kind]

    def reopen(self):
        return Session(self.root, self.session.path)

    def test_reused_id_and_middle_damage(self):
        session = self.session
        calls = Agent._raw_tool_calls(Reply("", [read("a")]))
        session.log_assistant("", calls)
        session.log_tool("a", "old")
        session.log_user("second")
        session.log_assistant("", calls)
        with session.path.open("ab") as stream:
            stream.write(b"{bad\n")
        session.log_user("third")
        raw = session.path.read_bytes()
        msgs = self.reopen().messages
        self.assertEqual(
            [message["role"] for message in msgs], ["assistant", "tool", "user", "assistant", "tool", "user"]
        )
        self.assertIn("结果未知", msgs[-2]["content"])
        self.assertEqual(self.reopen().messages, msgs)
        self.assertEqual(session.path.read_bytes(), raw)

    def test_torn_tail_then_append(self):
        session = self.session
        session.log_assistant("", Agent._raw_tool_calls(Reply("", [read("a"), read("b")])))
        session.log_tool("a", "ok")
        with session.path.open("ab") as stream:
            stream.write(b'{"t":"tool","msg":"\xe5')
        resumed = self.reopen()
        self.assertEqual(resumed.messages[-1]["tool_call_id"], "b")
        resumed.log_user("继续")
        self.assertEqual(resumed.messages, self.reopen().messages)

    def test_valid_unterminated_tail(self):
        session = self.session
        session.log_user("one")
        session.path.write_bytes(session.path.read_bytes().rstrip())
        self.reopen().log_user("two")
        self.assertEqual([message["content"] for message in self.reopen().messages], ["one", "two"])

    def test_interrupt_stops_whole_batch(self):
        agent = self.build(read("a"), read("b"))
        tool = agent.tools["read"].run = Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            agent.run("go")
        tool.assert_called_once()
        self.assertEqual(len(agent.model.inputs), 1)
        self.assertEqual(agent.stop_reason, "interrupted")
        self.assertIsNone(self.session.run_id)
        self.assertIn("结果未知", self.session.messages[-2]["content"])
        self.assertIn("未执行", self.session.messages[-1]["content"])
        self.assertEqual(self.session.messages, self.reopen().messages)
        self.assertEqual([event["status"] for event in self.events("tool")], ["interrupted"] * 2)

    def test_ui_cancel_after_first(self):
        ui = Mock(cancelled=False)
        ui.tool_result.side_effect = lambda *_: setattr(ui, "cancelled", True)
        agent = self.build(read("a"), read("b"), ui=ui, preset="control")
        with self.assertRaises(KeyboardInterrupt):
            agent.run("go")
        self.assertEqual([event["status"] for event in self.events("tool")], ["ok", "interrupted"])
        self.assertEqual(len(agent.model.inputs), 1)

    def test_display_isolation(self):
        ui = Mock(cancelled=False)
        ui.observe.side_effect = ValueError("test")
        ui.tool_result.side_effect = OSError("test")
        ui.context_start.side_effect = lambda messages, *_: messages.clear()
        agent = self.build(read("a"), read("b"), ui=ui)
        self.assertEqual(agent.run("go"), "done")
        msgs, schema = agent.model.inputs[1]
        self.assertEqual([message["tool_call_id"] for message in msgs[-2:]], ["a", "b"])
        self.assertEqual([tool["function"]["name"] for tool in schema], ["bash", "read", "write"])
        self.assertEqual({event["callback"] for event in self.events("ui_error")}, {"observe", "tool_result"})
        self.assertIsNone(self.session.run_id)

    def test_cancel_during_approval_never_starts_tool(self):
        call = ToolCall("w", "write", {"path": "a.txt", "content": "new"})
        agent = self.build(call, read("b"))
        self.ctx.confirm = Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            agent.run("go")
        self.assertEqual(self.path.read_text(encoding="utf-8"), "文" * 500)
        self.assertEqual(len(agent.model.inputs), 1)
        self.assertEqual(agent.stop_reason, "interrupted")
        self.assertTrue(all("未执行" in message["content"] for message in self.session.messages[-2:]))
        self.assertEqual(self.session.messages, self.reopen().messages)

    def test_malformed_function_does_not_enter_recovered_request(self):
        session = self.session
        session.log_user("start")
        session.log_assistant("", [{"id": "bad"}])
        session.log_tool("bad", "invalid")
        session.log_user("continue")
        self.assertEqual([message["content"] for message in self.reopen().messages], ["start", "continue"])

    def test_approval_error_stops_and_pairs(self):
        call = ToolCall("w", "write", {"path": "a.txt", "content": "new"})
        agent = self.build(call, read("b"))
        self.ctx.confirm = Mock(side_effect=RuntimeError("approval"))
        with self.assertRaisesRegex(RuntimeError, "approval"):
            agent.run("go")
        self.assertEqual(self.path.read_text(encoding="utf-8"), "文" * 500)
        self.assertEqual(self.session.messages, self.reopen().messages)
        self.assertEqual([message["role"] for message in self.session.messages[-2:]], ["tool", "tool"])
        agent.run("next")
        self.assertEqual(self.session.messages, self.reopen().messages)

    def test_denial_is_not_cancellation(self):
        call = ToolCall("w", "write", {"path": "a.txt", "content": "new"})
        agent = self.build(call, read("b"))
        self.assertEqual(agent.run("go"), "done")
        self.assertEqual([event["status"] for event in self.events("tool")], ["denied", "ok"])

    def test_log_failure_stops_before_request(self):
        agent = self.build(read("a"))
        with patch.object(Path, "open", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                agent.run("go")
        self.assertIsNone(self.session.run_id)
        with self.assertRaises(RuntimeError):
            agent.run("again")
        self.assertFalse(agent.model.inputs)

    def test_budget_and_request_differ(self):
        self.ctx.output_chars = 150
        agent = self.build(read("a"), context_chars=100, keep_recent=0)
        agent.run("go")
        (policy,) = self.events("result_policy")
        self.assertEqual(policy["retained_chars"], 150)
        self.assertEqual(policy["delivered_chars"], 150 + policy["metadata_chars"])
        self.assertEqual(policy["original_chars"], 150 + policy["omitted_chars"])
        (obs,) = self.events("model")[1]["request"]["tool_messages"]
        self.assertEqual(obs["request_visible_chars"], len(agent.model.inputs[1][0][-1]["content"]))
        self.assertLess(obs["request_visible_chars"], policy["delivered_chars"])
        self.assertEqual(len(self.session.messages[-2]["content"]), policy["delivered_chars"])
        self.assertEqual(self.events("start")[0]["limits"]["keep_recent"], 0)

    def test_budget_validation(self):
        for kwargs in (dict(context_chars=0), dict(keep_recent=-1)):
            with self.assertRaises(ValueError):
                self.build(**kwargs)
        with self.assertRaises(ValueError):
            ToolContext(self.root, lambda _: False, output_chars=0)

    def test_delivery_does_not_parse_marker_in_data(self):
        self.path.write_text("...[中间省略 123 字符]...", encoding="utf-8")
        agent = self.build(read("a"))
        agent.run("go")
        self.assertEqual(self.events("result_policy")[0]["omitted_chars"], 0)

    def test_lab_paths_count_body_and_overhead(self):
        task = {"prompt": "读日志", "files": {"test.log": "x" * 4096}}
        for opts, size in [
            ({"truncate": "none"}, 4098),
            ({}, 1622),
            ({"result": "preview_ref"}, 1600),
            ({"head_percent": 30}, 1600),
            ({"result": "preview_ref_search"}, 1600),
            ({"result": "file"}, None),
        ]:
            with self.subTest(opts=opts):
                call = ToolCall("r", "read", {"path": "test.log"})
                agent = Experiment(Script(call), Session(self.root), task, resolve("base", opts))
                agent.run(task["prompt"])
                (event,) = agent.result_events
                self.assertEqual(event["call_id"], "r")
                self.assertEqual(event["original_chars"], event["omitted_chars"] + event["retained_chars"])
                self.assertEqual(event["delivered_chars"], event["metadata_chars"] + event["retained_chars"])
                self.assertEqual(len(agent.model.inputs[1][0][-1]["content"]), event["delivered_chars"])
                if size:
                    self.assertEqual(event["delivered_chars"], size)
                else:
                    self.assertEqual(event["retained_chars"], 0)

    def test_file_fetch_is_traced_without_changing_body(self):
        task = {"prompt": "读日志", "files": {"test.log": "x" * 4096}}
        agent = Experiment(Script(), self.session, task, resolve("base", {"result": "file"}))
        agent._execute(ToolCall("read1", "read", {"path": "test.log"}), 1)
        ref = agent.result_events[0]["ref"]
        result = agent._execute(ToolCall("fetch1", "fetch", {"path": ref, "offset": 7}), 2)
        self.assertEqual(result, agent.refs[ref][7:1607])
        (event,) = self.events("recovery")
        self.assertEqual((event["turn"], event["call_id"], event["header_chars"]), (2, "fetch1", 0))
        self.assertEqual(agent.policy_metrics()["fetch_calls"], 1)

    def test_delta_failure_does_not_retry(self):
        def respond(req):
            return httpx.Response(
                200, json={"choices": [{"finish_reason": "stop", "message": {"content": "done"}}]}
            )

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            with patch("agent.model.httpx.Client", return_value=client):
                model = ModelClient("http://mock", "stub", "", on_delta=Mock(side_effect=ValueError))
            with self.assertLogs("agent.model", level="WARNING"):
                self.assertEqual(model.chat([], []).text, "done")
            self.assertEqual(model.attempts, 1)
            model.on_delta = Mock(side_effect=KeyboardInterrupt)
            with self.assertRaises(KeyboardInterrupt):
                model.chat([], [])
