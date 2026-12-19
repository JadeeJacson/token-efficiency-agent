"""Preview a batch by default. Live runs use the original ledger and explicit caps."""
import argparse
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from agent.config import get_profile, load_config
from r7.query import encode
from agent.metrics import sums, tokens
from evals.engine import atomic
from evals.provenance import environment, fingerprint, revision, sources
from evals.scale.budget import Ledger, ScaleClient
from r6.__main__ import limits
from r7.__main__ import enough, implementation as legacy_sources

from . import VERSION, memory, recovery
from .plan import FROZEN, SEEDS, PARTS, CANDIDATES, plan
from .report import pair_signature, row_grade, validate, write


def implementation():
    paths = sorted("evals/r62_r72_refine/"+p.name for p in Path(__file__).parent.glob("*.py"))
    return fingerprint([legacy_sources(),sources(*paths,"lab/recovery_v3.py","lab/memory_v3.py")])


def parameters(args, profile):
    details = None
    if profile:
        if not profile.prices or not {"input","output","cached"}<=profile.prices.keys():
            raise ValueError("检查 profile 的 input/cached/output 单价")
        details = dict(name=profile.name,model=profile.model,prices=profile.prices,
                       effort=profile.reasoning_effort,thinking=profile.enable_thinking,
                       endpoint_sha=fingerprint(profile.base_url))
    return dict(version=VERSION,implementation=implementation(),mode="live" if profile else "offline",
                profile=details,window=args.window,max_tokens=args.max_tokens,headroom=args.headroom)


def frozen_file(path,group,settings):
    if group not in FROZEN or not path:
        raise ValueError("请提供适用于本批次的冻结文件 --frozen")
    f = json.loads(path.read_text(encoding="utf8"))
    digest = f.pop("sha")
    if (fingerprint(f)!=digest or f["target"]!=group or f["settings"]!=settings
            or f["candidate"] not in CANDIDATES[group.split("-")[0]]):
        raise ValueError("冻结指纹、目标批次或运行设置不一致")
    jobs = plan(group,freeze=f)
    if f["jobs_sha"]!=fingerprint(jobs):
        raise ValueError("留验清单与冻结版本不一致")
    return dict(f,sha=digest)


def input_upper(messages,schema):
    return len(encode([messages,schema]).encode())+512+16*(len(messages)+len(schema))


class BoundedClient(ScaleClient):
    """Conservative byte-based input cap for large memory prompts (before send)."""
    def call(self, role, messages, schema):
        size=input_upper(messages,schema)
        if size>120_000:
            raise RuntimeError("input_preflight_120k_bytes")
        return super().call(role,messages,schema)


class Script:
    model = "offline-script"
    stream = False

    def __init__(self,call):
        self.reply = call
        self.calls = []

    def chat(self,messages,tools):
        if input_upper(messages,tools)>120_000:
            raise RuntimeError("input_preflight_120k_bytes")
        self.calls.append(dict(messages=messages,tools=tools,usage={},cost=None))
        return self.reply(len(self.calls),messages,tools)


def trial(job,folder,client=None):
    module = recovery if job["point"]=="R6.2" else memory
    client = Script(module.script) if client is None else client
    started = perf_counter()
    data = module.run(job,folder,client)
    ms = round(1000*(perf_counter()-started),3)
    costs = [c["cost"] for c in client.calls]
    usage=sums([tokens(c["usage"]) for c in client.calls])
    prices=client.profile("main").prices if isinstance(client,ScaleClient) else None
    uncached=((usage["input"]*prices["input"]+usage["output"]*prices["output"])/1_000_000
              if prices and None not in (usage["input"],usage["output"]) else None)
    return dict(**{k:v for k,v in job.items() if k!="material"},
                material_sha=fingerprint(job["material"]),data=data,**row_grade(job,data),
                ms=ms,requests=len(client.calls),max_request_upper=max((input_upper(c["messages"],c["tools"]) for c in client.calls),default=0),usage=usage,uncached_cost=uncached,
                attempts=[c["attempt"] for c in client.calls if "attempt" in c],
                cost=sum(costs) if costs and None not in costs else None)


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("group",choices=SEEDS)
    p.add_argument("--part",choices=PARTS,default="all")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--offline",action="store_true")
    mode.add_argument("--live",action="store_true")
    p.add_argument("--frozen",type=Path)
    p.add_argument("--resume",action="store_true")
    p.add_argument("--out",type=Path)
    p.add_argument("--profile",default="flash38")
    p.add_argument("--config",type=Path,default=Path("config.toml"))
    p.add_argument("--window",type=int)
    p.add_argument("--max-tokens",type=int,default=4096)
    p.add_argument("--headroom",type=int,default=512)
    p.add_argument("--max-total-tokens",type=int)
    p.add_argument("--max-cny",type=float)
    p.add_argument("--max-requests",type=int)
    return p


def main(a):
    preview = not (a.live or a.offline)
    if preview:
        if a.resume or a.out or a.frozen:
            raise ValueError("预览只需 group/part，运行时指定模式")
        jobs = plan(a.group,a.part)
        print(VERSION,a.group,a.part,len(jobs),"试次",len({j["pair"] for j in jobs}),"配对材料",
              "API 上界",sum(j["cap"] for j in jobs),dict(Counter(j["arm"] for j in jobs)))
        return 0
    if not a.out:
        raise ValueError("运行需指定 --out")
    if a.frozen and a.group not in FROZEN:
        raise ValueError("开发批次无需冻结文件")
    profile = get_profile(load_config(a.config),a.profile) if a.live else None
    settings = parameters(a,profile)
    freeze = frozen_file(a.frozen,a.group,settings) if a.frozen or (a.live and a.group in FROZEN) else None
    jobs = plan(a.group,a.part,freeze)
    caps = limits(a,sum(j["cap"] for j in jobs)) if profile else {}
    if profile:
        a.job_tokens = min(6*a.window,a.max_total_tokens)
    spec = dict(settings=settings,group=a.group,part=a.part,freeze=freeze,jobs=jobs)
    root = a.out
    if a.resume:
        manifest = json.loads((root/"manifest.json").read_text(encoding="utf-8"))
        if any(manifest[k]!=v for k,v in spec.items()):
            raise ValueError("续跑设置、题库、源码或冻结文件不一致")
    else:
        root.mkdir(parents=True,exist_ok=False)
        (root/"rows").mkdir()
        manifest = dict(**spec,environment=environment(),revision=revision())
        atomic(root/"manifest.json",manifest)
    lock = root/".running"
    lock.touch(exist_ok=False)
    try:
        ledger = Ledger(root,a,profile) if profile else None
        rows, pending, signatures = [], [], {}
        for job in jobs:
            path = root/"rows"/(job["key"]+".json")
            if path.exists():
                row = json.loads(path.read_text(encoding="utf-8"))
                validate(row,job,settings["profile"])
                if row["unsafe"] or (not ledger and not row["strict"]):
                    raise ValueError("已有安全或机制失败，保留原产物")
                signature = pair_signature(row)
                if signatures.setdefault(row["pair"],signature)!=signature:
                    raise ValueError("已有配对不一致，保留原产物")
                rows.append(row)
            else:
                pending.append((job,path))
        if ledger:
            state = ledger.summary(rows)
            ids = sorted(n for row in rows for n in row["attempts"])
            if (any(state[k] for k in ("unknown","unassigned","missing_requests"))
                    or ids!=list(range(1,ledger.used+1))
                    or any(ledger.attempts[n-1]["job"]!=r["key"] for r in rows for n in r["attempts"])):
                raise ValueError("账本存在未确认请求，保留并核对原目录")
            with (root/"limits.jsonl").open("a",encoding="utf-8") as f:
                print(json.dumps(caps),file=f)
        error = None
        try:
            for job,path in pending:
                if ledger and not enough(ledger,job["cap"]):
                    break
                client = (BoundedClient(job,{"base":profile},ledger,root,a.max_tokens) if ledger else None)
                with TemporaryDirectory(dir=root) as work:
                    row = trial(job,Path(work),client)
                atomic(path,row)
                rows.append(row)
                validate(row,job,settings["profile"])
                if ledger:
                    print(len(rows),job["key"],"strict",row["strict"],flush=True)
                if row["unsafe"] or (not ledger and not row["strict"]):
                    break
                signature = pair_signature(row)
                if signatures.setdefault(row["pair"],signature)!=signature:
                    error = "pair_mismatch"
                    break
        except BaseException as exc:
            error = type(exc).__name__
            raise
        finally:
            r = write(root,manifest,rows,ledger,error)
            print(root,"complete",r["complete"],"rows",r["n"],"pending",r["pending"],
                  "unsafe",r["unsafe"],"unexpected",r["unexpected"],"pause",r["budget"].get("pause"))
        return 0 if r["complete"] else 1
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
