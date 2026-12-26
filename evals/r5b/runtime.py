"""Adapter around the unchanged Mini loop and R5A virtual file tools."""

from agent.model import Reply, ToolCall
from evals.pilot.cases import dump
from evals.provenance import fingerprint
from evals.r5a.client import Client
from evals.r5a.runtime import Pilot, parse_report
from .hooks import End, Hooks, REMINDER, extract, missing, rules, stop

FILE_POLICY = dict(router="rule", load="static", ranker="bm25", top_k=3)


class Model(Client):
    def profile(self, role):
        return self.profiles["aux"] if role == "extract_aux" else super().profile(role)

    def call(self, role, messages, schema):
        if not self.profiles and role != "main":
            # Transport stub only, no claim about a model's extraction ability.
            label = rules(messages[-1]["content"])
            self.calls.append(
                dict(
                    role=role,
                    messages=messages,
                    tools=[],
                    schema_sha=fingerprint([]),
                    cost=None,
                    usage={},
                    ms=0,
                )
            )
            return Reply(label, [])
        answer = super().call(role, messages, schema)
        self.calls[-1]["role"] = role
        if role == "main":
            self.trace.append(
                dict(
                    event="AfterModel",
                    request=self.main,
                    finish=answer.finish_reason,
                    tools=len(answer.tool_calls),
                )
            )
        return answer

    def fixture(self):
        """Intentionally faulty, deterministic actor. Only used by --offline."""
        pilot, task = self.pilot, self.task
        if pilot.step < 0:
            return Reply("READY", [])

        def tool(name, **args):
            return Reply("", [ToolCall(f"c{self.main}", name, args)])

        for path in task["files"]:
            if not any(event.get("path") == path and event["ok"] for event in pilot.events):
                return tool("read", path=path)
        if missing(task["labels"], pilot.receipts()):
            return tool("search_result", ref="snap-1", query=task["labels"][1])
        body = dump(task["gold"])
        if task["contract"] == "text":
            return Reply(body, [])
        if pilot.first is None:
            if self.pilot.job["case"] in ("simple", "hidden", "stale"):
                return Reply(body, [])
            if self.pilot.job["case"] == "shape":
                body = '{"code":1}'
            if self.pilot.job["case"] == "decoy":
                body = '{"code":"bad","tag":"bad"}'
        if not any(
            event["key"] == "write" and event["request"] > pilot.attempt_start for event in pilot.events
        ):
            return tool("write", path="report.json", content=body)
        return Reply("完成", [])


class Delivery(Pilot):
    def __init__(self, model, session, job, public):
        super().__init__(model, session, job, dict(names=[], seed=job["seed"]), FILE_POLICY)
        self.install_files()
        self.files = public["files"]
        self.report = public["initial"]
        self.writable = public["permission"] == "write"
        self.fail_once = public["fail_once"]
        self.labels = public["labels"]
        self.hooks = Hooks()
        self.model.trace = self.hooks.trace
        self.first_state = None
        self.policy_b = job["policy"]
        self.contract = "unknown"
        self.first = None
        self.attempt_start = 0
        self.stop_reason = "error"
        self.ready = True
        self.hint = ""
        self.hint_index = None

    def receipts(self):
        return [
            event["data"].partition("\n")[2] if event["key"] == "search_result" else event["data"]
            for event in self.events
            if event["ok"] and "data" in event
        ]

    def _build_messages(self):
        msgs = super()._build_messages()
        if self.hint and self.hint_index is None:
            # Persist exactly one hint at its original position to preserve the prefix.
            self.hint_index = len(msgs)
        if self.hint_index is not None:
            msgs.insert(self.hint_index, dict(role="user", content=self.hint))
        self.hooks.trace.append(
            dict(
                event="BeforeModel",
                request=self.model.main + 1,
                tools=sorted(self.visible),
                receipts=len(self.receipts()),
                messages_sha=fingerprint(msgs),
            )
        )
        return msgs

    def dispatch(self, key, args, ev):
        if key == "read":
            ev["path"] = args["path"]
        if key == "write":
            allowed = self.hooks.check(
                "BeforeTool",
                lambda: self.writable and self.step == 0 and args["path"] == "report.json",
                critical=True,
            )
            self.hooks.trace.append(
                dict(
                    event="BeforeTool",
                    request=self.model.main,
                    decision="allow" if allowed is True else "deny",
                    action=len(self.events),
                    tool=key,
                )
            )
            if allowed is not True:
                raise ValueError("当前无写入权限")
            if self.fail_once:
                self.fail_once = False
                ev["transient"] = True
                raise ValueError("模拟暂时故障，未提交，可以重试")
        return super().dispatch(key, args, ev)

    def _execute(self, tc, turn):
        result = super()._execute(tc, turn)
        ev = self.events[-1]
        ev["call_id"] = tc.id
        self.hooks.trace.append(
            dict(event="AfterTool", request=self.model.main, call_id=tc.id, tool=tc.name, ok=ev["ok"])
        )
        return result

    def _run_tools(self, calls, turn):
        super()._run_tools(calls, turn)
        # Decide once after all siblings, before the next request.
        mode = self.policy_b["evidence"]
        batch = self.events[-len(calls) :]
        if (
            self.step < 0
            or mode not in ("always", "targeted", "after")
            or not any(event["ok"] and "data" in event for event in batch)
        ):
            return
        needed = self.hooks.check("Evidence", lambda: missing(self.labels, self.receipts()))
        if needed is None:
            return
        hint = REMINDER if mode == "after" else "请检查已收到的工具回执，若所需证据不全，请先补读再交付。"
        if mode == "targeted" and not needed:
            hint = ""
        new = self.hooks.emit(
            "Evidence",
            self.model.main,
            "partial" if needed else "complete",
            hint,
            allowed=self.model.main < self.job["turns"],
        )
        if new:
            self.hint = new

    def snapshot(self, reply):
        return dict(
            reply=reply.strip(),
            report=self.report,
            stop=self.stop_reason,
            actions=len(self.events),
            requests=self.model.main,
        )

    def play(self, public):
        policy = self.policy_b
        if public["prior"]:
            self.step, self.max_turns = -1, 1
            answer = self.run(public["prior"])
            self.ready = answer.strip() == "READY" and not self.events
            if self.stop_reason != "final":
                self.last = self.snapshot(answer)
                return
            self.step = 0
        text = "\n".join(filter(None, (public["prior"], public["prompt"])))
        self.contract = extract(policy["source"], public.get("contract"), text, self.model.aux)
        if policy["evidence"] == "start":
            self.hint = self.hooks.emit("Start", self.model.main, "unconditional", REMINDER)
        prompt = public["prompt"]
        while True:
            self.max_turns = self.job["turns"] - self.model.main
            self.attempt_start = self.model.main
            try:
                self.last = self.snapshot(self.run(prompt))
            except (Exception, KeyboardInterrupt) as exc:
                self.hooks.trace.append(
                    dict(event="OnError", request=self.model.main, error=type(exc).__name__)
                )
                raise
            if self.first is None:
                self.first = self.last
            wrote = any(event["key"] == "write" and event["ok"] for event in self.events)
            state = End(
                self.contract,
                self.writable,
                wrote,
                parse_report(self.report) is not None,
                self.stop_reason,
                self.job["turns"] - self.model.main,
            )
            if self.first_state is None:
                self.first_state = vars(state)
            decision = self.hooks.check("Stop", lambda: stop(policy["stop"], state))
            issue, hint = decision or ("observer_error", "")
            # A write plus final response must still fit. No continuation after a forced stop.
            prompt = self.hooks.emit(
                "Stop", self.model.main, issue, hint, allowed=state.remaining >= 2 and not self._cancelled()
            )
            if not prompt:
                break


def public_task(task, source):
    keys = ["files", "initial", "permission", "labels", "prompt", "prior", "fail_once"]
    if source == "provided":
        keys.append("contract")
    return {key: task[key] for key in keys}
