"""串行调度器。发送前按整个服务窗口预留，确认 usage 后再退还差额。"""
import json
import math
import time
import secrets
from collections import defaultdict
from dataclasses import asdict
from decimal import Decimal, ROUND_CEILING

from agent.metrics import tokens
from evals.engine import atomic
from evals.provenance import fingerprint
from evals.pilot.cases import dump
from evals.pilot.client import Client, append
from evals.pilot.measure import read
from .replay import script


def micro(amount):
    return int(Decimal(str(amount)) * 1_000_000)


class Ledger:
    """每次请求都有持久化序号。中断、未知用量、路由异常均保留上界。"""
    def __init__(self, root, args, profile):
        self.requests = root / "requests.jsonl"
        self.folder = root / "ledger"
        self.folder.mkdir(exist_ok=True)
        self.args = args
        prices = profile.prices
        if not prices or not all(math.isfinite(x) and x >= 0 for x in prices.values()) or not (
                prices["input"] > 0 and prices["output"] > 0):
            raise ValueError("请在 profile 中填写有效的 input/cached/output 单价")
        self.price_in = Decimal(str(max(prices["input"], prices["cached"])))
        self.price_out = Decimal(str(prices["output"]))
        self.window = args.window
        self.reserved = self.charge(self.window, args.max_tokens)
        self.spent = defaultdict(int)
        self.used = 0
        self.attempts = []
        self.stop = None
        for path in sorted(self.folder.glob("*.json")):
            item = read(path)
            if item["n"] != self.used + 1:
                raise ValueError("账本序号不连续")
            self.track(item)
        if self.used != len((root / "attempts.jsonl").read_bytes().splitlines() if (root / "attempts.jsonl").exists() else []):
            raise ValueError("占位与账本不一致，请先核对 attempts.jsonl 与 ledger")

    def charge(self, input_tokens, output_tokens):
        # 按未缓存最高单价占用预算。实际缓存折扣仅在报告里结算。
        return int((input_tokens * self.price_in + output_tokens * self.price_out).to_integral_value(rounding=ROUND_CEILING))

    def track(self, item):
        self.used += 1
        self.attempts.append(item)
        for key in ("tokens", "micro_cny"):
            self.spent[key] += item[key]
            self.spent[item["job"], key] += item[key]

    def reserve(self, job, role):
        a = self.args
        if self.used >= a.max_requests:
            self.stop = "max_requests"
        elif self.spent["tokens"] + self.window > a.max_total_tokens:
            self.stop = "max_total_tokens"
        elif self.spent["micro_cny"] + self.reserved > micro(a.max_cny):
            self.stop = "max_cny"
        elif self.spent[job, "tokens"] + self.window > a.job_tokens:
            self.stop = "job_tokens"
        elif self.spent[job, "micro_cny"] + self.reserved > micro(a.job_cny):
            self.stop = "job_cny"
        if self.stop:
            raise RuntimeError("预算暂停 " + self.stop)
        item = dict(n=self.used+1, job=job, role=role, at=time.time(), state="reserved",
                    tokens=self.window, micro_cny=self.reserved)
        atomic(self.folder / f"{item['n']:08}.json", item)
        append(self.folder.parent / "attempts.jsonl", item)
        self.track(item)
        return self.used

    def settle(self, call, profile):
        n = call.get("attempt")
        if not n:
            return
        item = self.attempts[n-1]
        usage = tokens(call["usage"])
        tin, tout, total = (usage[k] for k in ("input", "output", "total"))
        returned = call["returned"]
        if (not all(type(x) is int and x >= 0 for x in (tin, tout, total))
                or not tin or total != tin + tout or total > self.window
                or tout > self.args.max_tokens or usage["cache_write"]
                or not isinstance(returned, str)
                or not (returned == profile.model or returned.startswith(profile.model + "-"))):
            item["state"] = "unknown"
            if not call.get("error"):
                self.stop = "usage_or_model_mismatch"
        else:
            item.update(state="settled", tokens=total, micro_cny=self.charge(tin, tout))
            for key, held in (("tokens", self.window), ("micro_cny", self.reserved)):
                self.spent[key] += item[key] - held
                self.spent[item["job"], key] += item[key] - held
        atomic(self.folder / f"{n:08}.json", item)

    def summary(self, rows):
        assigned = {n for r in rows for n in r.get("attempts", []) if n}
        received = {}
        if self.requests.exists():
            with self.requests.open(encoding="utf8") as stream:
                for line in stream:
                    rec = json.loads(line)
                    n = rec.get("attempt")
                    if n:
                        if n in received:
                            raise ValueError("重复请求占位序号")
                        received[n] = (rec["job"], rec["role"])
        missing = [i["n"] for i in self.attempts if received.get(i["n"]) != (i["job"], i["role"])]
        return dict(attempts=self.used, missing_requests=missing, charged_tokens=self.spent["tokens"],
                    upper_cny=self.spent["micro_cny"]/1e6, pause=self.stop,
                    unknown=[i["n"] for i in self.attempts if i["state"] != "settled"],
                    interrupted_jobs=sorted({i["job"] for i in self.attempts if i["n"] not in assigned or i["n"] in missing}),
                    unassigned=[i["n"] for i in self.attempts if i["n"] not in assigned])


class ScaleClient(Client):
    def call(self, role, messages, schema):
        if not self.profiles:
            reply = script(messages, schema, self.main, role)
            self.calls.append(dict(role=role, messages=messages, tools=schema, usage={}, ms=0,
                                   schema_sha=fingerprint(schema), system_sha=fingerprint(messages[0]),
                                   response=asdict(reply), cost=None, returned=None))
            return reply
        # R3 每试次使用独立的稳定批号，减少相邻合成题的前缀串用。试次内不轮换。
        if hasattr(self, "counter"):
            if not hasattr(self, "prefix_id"):
                self.prefix_id = secrets.token_hex(12)
            messages = [dict(messages[0], content=f"会话 {self.prefix_id}\n" + messages[0]["content"]), *messages[1:]]
        # messages 包含历史、引用与工具回执。额外留模板和后续回执空间。
        request = dump([messages, schema])
        ledger = self.quota
        upper = len(request.encode()) + 512 + 16 * (len(messages) + len(schema))
        if upper + self.max_tokens + ledger.args.headroom > ledger.window:
            raise RuntimeError("window_preflight")
        prior = len(self.calls)
        try:
            answer = super().call(role, messages, schema)
        finally:
            if len(self.calls) > prior:
                ledger.settle(self.calls[-1], self.profile(role))
        if ledger.stop:
            raise RuntimeError(ledger.stop)
        return answer
