"""Request journal. Only completed, input-matched responses are replayed."""
from contextlib import contextmanager
from dataclasses import asdict
import json
import os
from time import perf_counter
from agent.metrics import tokens,cost
from .matrix import digest,dump


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def store(path,obj):
    tmp=path.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8",newline="\n") as f:
        f.write(dump(obj))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,path)


@contextmanager
def exclusive(folder):
    # OS releases the lock even after an abrupt exit.
    with (folder/"run.lock").open("a+b") as f:
        if os.name=="nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield


class Pause(Exception):
    pass


def bill(reply,prices):
    if prices is None:
        return dict(total=0,amount=0,uncached=0,missing_cache=False)
    u=tokens(reply["usage"])
    if (not all(type(u[k]) is int and u[k]>=0 for k in ("input","output","total"))
        or u["input"]+u["output"]!=u["total"] or u["input"]==0):
        raise ValueError("用量缺失或不一致，需核对服务端账单")
    missing=u["cached"] is None
    if missing:
        u["cached"]=0
    if type(u["cached"]) is not int or not 0<=u["cached"]<=u["input"]:
        raise ValueError("缓存用量异常")
    amount=cost(u,prices)
    return dict(total=u["total"],amount=amount,uncached=cost(dict(u,cached=0),prices),missing_cache=missing)


def upper_bound(messages,tools,max_tokens,prices):
    # Conservative estimate for configured endpoints, not a provider-side quota.
    bound=len(dump([messages,tools]).encode())+2048+64*(len(messages)+len(tools))
    amount=(bound*max(prices["input"],prices["cached"])+max_tokens*prices["output"])/1e6
    return bound+max_tokens,amount


class Account:
    def __init__(self,folder,args,spec,api):
        self.folder,self.args,self.spec,self.api=folder,args,spec,api
        self.totals=dict(requests=0,total=0,amount=0.0,unknown=0)
        self.journal=folder/"inflight.json"
        self.prices=spec["prices"]

    def add(self,entry,unknown=False):
        self.totals["requests"]+=1
        self.totals["total"]+=entry["total"]
        self.totals["amount"]+=entry["amount"]
        self.totals["unknown"]+=int(unknown)

    def check(self,total,amount):
        a=self.args
        b=self.totals
        if b["requests"]+1>a.max_requests:
            raise Pause("requests")
        if total>a.window:
            raise Pause("window_preflight")
        if b["total"]+total>a.max_total_tokens:
            raise Pause("tokens")
        if b["amount"]+amount>a.max_cny:
            raise Pause("cny")

    def begin(self,job):
        self.job=job
        self.entries=[]
        self.index=0
        if self.journal.exists():
            buf=load(self.journal)
            if buf["key"]!=job["key"]:
                raise ValueError("未归档请求不属于下一试次")
            self.entries=buf["entries"]
            for item in self.entries:
                if item.get("pending") or item.get("lost"):
                    if item["amount"]<0 or item["total"]<=0:
                        raise ValueError("预留异常")
                self.add(item,bool(item.get("lost")))
            if self.entries and self.entries[-1].get("pending"):
                if not self.args.charge_unknown:
                    raise Pause("unknown_request")
                item=self.entries[-1]
                item.pop("pending")
                item["lost"]=True
                self.totals["unknown"]+=1
                self.flush()
        self.prior=sum(e.get("ms",0) for e in self.entries)

    def flush(self):
        store(self.journal,dict(key=self.job["key"],entries=self.entries))

    def __call__(self,role,messages,tools,state):
        sha=digest([role,messages,tools])
        while self.index<len(self.entries):
            e=self.entries[self.index]
            self.index+=1
            if e["sha"]!=sha or e["role"]!=role:
                raise ValueError("重放时请求变化")
            if e.get("lost"):
                if (e["total"],e["amount"])!=upper_bound(messages,tools,self.spec["max_tokens"],self.prices):
                    raise ValueError("原请求预留不同")
                continue
            if bill(e["reply"],self.prices)!=e["charge"]:
                raise ValueError("已结算用量不匹配")
            return e["reply"]
        start=perf_counter()
        item=dict(role=role,sha=sha)
        if self.api is None:
            from .oracle import answer
            reply=answer(role,messages,tools,state)
            self.entries.append(item)
        else:
            total,amount=upper_bound(messages,tools,self.spec["max_tokens"],self.prices)
            self.check(total,amount)
            item.update(pending=True,total=total,amount=amount)
            self.entries.append(item)
            self.flush()
            reply=asdict(self.api.chat(messages,tools))
            # Some endpoints return lone surrogate escapes. Preserve a parseable failure.
            reply=json.loads(dump(reply).encode(errors="replace"))
            if not isinstance(reply["text"],str):
                raise ValueError("模型返回非文本 content")
        charge=bill(reply,self.prices)
        item.pop("pending",None)
        item.update(ms=round((perf_counter()-start)*1000,3),reply=reply,charge=charge,
                    amount=charge["amount"],total=charge["total"])
        self.index+=1
        self.add(item)
        if self.api is not None:
            self.flush()
            if item["total"]>total or item["amount"]>amount+1e-10:
                raise Pause("estimate_exceeded")
        return reply


class Replay:
    def __init__(self,entries,settings):
        self.entries,self.settings=entries,settings
        self.index=0

    def __call__(self,role,messages,tools,state):
        while self.index<len(self.entries):
            e=self.entries[self.index]
            self.index+=1
            if e["sha"]!=digest([role,messages,tools]) or role!=e["role"]:
                raise ValueError("请求指纹不一致")
            if e.get("lost"):
                if (e["total"],e["amount"])!=upper_bound(messages,tools,self.settings["max_tokens"],self.settings["prices"]):
                    raise ValueError("未确认预留不一致")
                continue
            charge=bill(e["reply"],self.settings["prices"])
            if charge!=e["charge"] or (charge["total"],charge["amount"])!=(e["total"],e["amount"]):
                raise ValueError("费用重算不同")
            return e["reply"]
        raise ValueError("缺少模型回执")
