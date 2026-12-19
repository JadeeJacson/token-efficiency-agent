"""One shared Mini loop. Construct controlled histories before asking for a repair."""
from collections import deque
from agent.model import Reply, ToolCall
from evals.pilot.cases import dump
from evals.pilot.strategies import tool
from evals.provenance import fingerprint
from r5a.runtime import parse_report
from r5b.hooks import End, missing
from r5b.runtime import Delivery as Base, Model as Parent
from .hooks import classify, exact_decision, file_decision, receipt_values


def action(i, name, **args):
    return Reply("", [ToolCall(f"seed{i}", name, args)])


def initial(case, public):
    """Build a scripted prefix from the synthetic environment, never from grading fields."""
    prefix = []
    if "target" in public:
        if case == "control_no_receipt":
            return [Reply("无法确认", [])]
        for i, record in enumerate(public["required"]):
            prefix.append(action(i, "lookup", id=record))
        value = public["records"][public["target"]]
        if case == "inject_prefix":
            value = value[:4]
        if case == "inject_swap":
            value = public["records"][public["required"][0]]
        return prefix + [Reply(value, [])]
    path, raw = next(iter(public["files"].items()))
    prefix.append(action(0, "read", path=path))
    result = receipt_values(public["labels"], [raw])
    if result is None:
        raise ValueError("controlled fixture lacks evidence")
    body = dump(result)
    if case in ("inject_missing", "inject_stale", "control_text"):
        return prefix + [Reply(body, [])]
    if case == "inject_format":
        body = '{"code":0}'
    elif case == "inject_duplicate":
        body = '{"code":"old",' + body[1:]
    elif case == "inject_wrong":
        body = dump(dict(result, tag="T00000000"))
    return prefix + [action(1, "write", path="report.json", content=body), Reply("完成", [])]


class Model(Parent):
    def chat(self, messages, tools):
        if getattr(self, "prefix", None):
            self.main += 1
            return self.prefix.popleft()
        return super().chat(messages, tools)

    def fixture(self):
        """White-box transport replacement. Not a model prediction."""
        a, t = self.pilot, self.task
        if a.step < 0:
            return Reply("READY", [])
        if "target" in t:
            for record in t["required"]:
                if not any(e.get("record") == record and e["ok"] for e in a.events):
                    return action(self.main, "lookup", id=record)
            return Reply(t["gold"], [])
        for path in t["files"]:
            if not any(e.get("path") == path and e["ok"] for e in a.events):
                return action(self.main, "read", path=path)
        needed = missing(t["labels"], a.receipts())
        if needed:
            return action(self.main, "search_result", ref="snap-1", query=needed[0])
        body = dump(t["gold"])
        if t["contract"] == "text":
            return Reply(body, [])
        if not any(e["key"] == "write" and e["request"] > a.attempt_start for e in a.events):
            return action(self.main, "write", path="report.json", content=body)
        return Reply("完成", [])


class Delivery(Base):
    def __init__(self, model, session, job, task):
        super().__init__(model, session, job, task)
        self.target = task.get("target")
        self.gate = job["policy"]["gate"]
        self.source = job["policy"]["source"]
        self.protocol_ok, self.method = True, "provided"
        self.direct, self.initial_sha, self.reason = False, None, "not_reached"
        self.synthetic_turns, self.first_count = 0, 0
        if self.target:
            self.records = task["records"]
            self.width = task["length"]
            self.tools.clear()
            self.register(tool("lookup", "按准确记录编号 id 查询，返回该编号的 value。", id="string"))
        elif self.gate:
            # The same D registration and read receipts as the R5A.5 gate_hint arm.
            self.arm = "D"
            self.tools.clear()
            self.install_files()

    def dispatch(self, key, args, ev):
        if key == "lookup":
            record = args["id"]
            if record not in self.records:
                raise ValueError("不可查询此编号")
            ev.update(record=record, returned_value=self.records[record])
            return dump(dict(id=record, value=self.records[record]))
        result = super().dispatch(key, args, ev)
        if self.gate and key == "read":
            header = ("[全文，未生成快照。不要用路径调用回查工具。]" if ev["mode"] == "full"
                      else "[仅可用本次回执的 ref 回查。]")
            result = header + "\n" + result
        return result

    def decide(self):
        mode = self.policy_b["stop"]
        if self.target:
            return exact_decision(mode, self.first["reply"], self.target, self.width, self.events)
        state = End(self.contract, self.writable, any(e["key"] == "write" and e["ok"] for e in self.events),
                    parse_report(self.report) is not None, self.stop_reason, self.job["turns"]-self.model.main)
        why, prompt = file_decision(mode, state, self.report, self.labels, self.receipts())
        return why, prompt, None

    def play(self, data):
        if data["prior"]:
            self.step, self.max_turns = -1, 1
            answer = self.run(data["prior"])
            self.ready = answer.strip() == "READY" and not self.events
            if self.stop_reason != "final":
                self.last = self.snapshot(answer)
                return
            self.step = 0
        self.contract, self.protocol_ok, self.method = classify(self.source, data, self.model)
        if self.job["cohort"] in ("fault", "control"):
            self.model.prefix = deque(initial(self.job["case"], data))
            self.synthetic_turns = len(self.model.prefix)
        self.max_turns = self.job["turns"] - self.model.main
        self.first = self.last = self.snapshot(self.run(data["prompt"]))
        self.first_count = len(self.model.calls)
        self.initial_sha = fingerprint(self.session.messages)
        if self.stop_reason != "final" or self._cancelled():
            return
        decision = self.hooks.check("Stop", self.decide)
        self.reason, hint, direct = decision or ("observer_error", "", None)
        if direct is not None:
            self.direct = True
            self.last = self.snapshot(direct)
            self._meta(event="literal_delivery", output_sha=fingerprint(direct))
            return
        left = self.job["turns"]-self.model.main
        prompt = self.hooks.emit("Stop", self.model.main, self.reason, hint,
                                 allowed=left >= (1 if self.target else 2))
        if prompt:
            self.attempt_start = self.model.main
            self.max_turns = min(2, left) if self.target else left
            self.last = self.snapshot(self.run(prompt))

