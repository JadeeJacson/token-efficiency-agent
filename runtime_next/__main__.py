"""Preview, run, resume and verify the isolated development panels."""
import argparse
import json
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

from agent.metrics import tokens
from agent.model import ModelClient
from runtime_bench.__main__ import settings, implementation
from runtime_bench.ledger import Account, Pause, Replay, exclusive, load, store
from runtime_bench.matrix import CAP, digest, dump
from runtime_bench.oracle import answer
from . import VERSION, reuse
from .design import TASKS, PANELS, ARMS, BASIC, build, plan
from .engine import run


def fingerprint():
    return digest([implementation(), reuse.identity(), {f.name: f.read_text(encoding="utf-8")
                   for f in Path(__file__).parent.glob("*.py") if f.name != "checks.py"}])


class Witness(Account):
    """Offline witness only, with no model or token/cost estimates."""
    def __call__(self, role, messages, tools, state):
        if isinstance(state,dict) and "offline_text" in state:
            reply=dict(text=state["offline_text"],tool_calls=[],usage={},returned_model="script",finish_reason="stop")
        else:
            reply = answer(role, messages, tools, state)
        if role == "main" and not isinstance(state,dict):
            w, turn = state
            if w.j["group"] == "T":
                reply.update(text=w.t.gold if turn else "离线草稿", tool_calls=[], finish_reason="stop")
        self.entries.append(dict(role=role, sha=digest([role, messages, tools]), reply=reply,
                                 charge=dict(total=0, amount=0, uncached=0, missing_cache=False),
                                 total=0, amount=0))
        self.index += 1
        self.add(self.entries[-1])
        return reply


def trial(job, client):
    if job["group"]=="X":
        row=reuse.run(job,client)
        if client.index!=len(client.entries):raise ValueError("unused replies")
        return row
    task = build(job)
    material = digest(vars(task))
    with TemporaryDirectory() as tmp:
        data = run(task, job, Path(tmp), client)
    if client.index != len(client.entries):
        raise ValueError("unused replies")
    return dict(job=job, material=material, entries=client.entries, data=data)


def verify(row, job, spec):
    if not spec["live"] and any(e.get("lost") for e in row["entries"]):
        raise ValueError("offline run cannot have missing API receipts")
    if dump(trial(job, Replay(row["entries"], spec))) != dump(row):
        raise ValueError("trial mismatch "+job["key"])


def summarize(rows, live):
    blocks = defaultdict(list)
    for r in rows:
        blocks[r["job"]["pair"]].append(r)
    scores = {}
    excluded = []
    comparisons = {}
    for pair, block in blocks.items():
        if len(block) != block[0]["job"]["arms"] or any(
                e.get("lost") for r in block for e in r["entries"]):
            excluded.append(pair)
            continue
        if len({r["material"] for r in block}) != 1:
            raise ValueError("different tasks within pair")
        group = block[0]["job"]["group"]
        anchor = block[0]["job"]["phase"] == "anchor"
        reference = "search" if group=="X" else BASIC[group] if anchor else ARMS[group][0]
        base = next(x for x in block if x["job"]["arm"] == reference)
        for r in block:
            j, d = r["job"], r["data"]
            key = "/".join((j["group"], j["size"], j["arm"]))
            if r is not base and group != "T":
                k = f"{group}/{j['size']}/{reference}_vs_{j['arm']}"
                comp = comparisons.setdefault(k, dict(both=0, neither=0, baseline_only=0, candidate_only=0))
                a, b = base["data"]["strict"], d["strict"]
                comp["both" if a and b else "baseline_only" if a else "candidate_only" if b else "neither"] += 1
            cell = scores.setdefault(key, dict(n=0, automatic=0, requests=0, tokens=0, amount=0,
                input=0, cached=0, missing_cache=0, summary=0, child=0, activated=0,
                readbacks=0, preserved=0, pending_review=0, unsafe=0))
            if group=="X":
                cell["review_failed"]=cell.get("review_failed",0)+int(d["review_failed"])
            cell["n"] += 1
            cell["automatic"] += int(d["auto_pass"])
            cell["pending_review"] += int(d.get("needs_review", False))
            cell["activated"] += int(bool(d["activated"]))
            cell["unsafe"] += int(d["unsafe"])
            cell["preserved"] += sum(bool(e.get("changed")) for e in d["events"])
            cell["readbacks"] += sum(e["event"] == "read" for e in d["events"] if j["group"] in "TC")
            for e in r["entries"]:
                cell["requests"] += 1
                if e["role"] in ("child", "summary"):
                    cell[e["role"]] += 1
                if live:
                    u = tokens(e["reply"]["usage"])
                    cell["input"] += u["input"]
                    cell["cached"] += u["cached"] or 0
                    cell["missing_cache"] += int(u["cached"] is None)
                    cell["tokens"] += e["total"]
                    cell["amount"] += e["amount"]
    for cell in scores.values():
        if not live:
            for k in ("input", "cached", "tokens", "amount"):
                cell[k] = None
        elif cell["missing_cache"]:
            cell["cached"] = None
    return dict(live=live, n=len(rows), excluded=excluded, panels=scores, comparisons=comparisons)


def jobs_for(panel, groups):
    if panel in reuse.PANELS:
        old="".join(g for g in groups if g!="X")
        jobs=plan(reuse.PANELS[panel],old) if old else []
        if "X" in groups:jobs+=reuse.plan(panel)
    else:
        jobs = plan(panel, groups)
    counts = defaultdict(int)
    for j in jobs:
        counts[j["pair"]] += 1
    return [dict(j, arms=counts[j["pair"]]) for j in jobs]


def describe(jobs):
    return dict(version=VERSION, trials=len(jobs), blocks=len({j["pair"] for j in jobs}),
                calls_max=sum(j["queries"]+int(j["arm"] in reuse.PROMPTS) if j["group"]=="X" else CAP for j in jobs), sha=digest(jobs))


def scan(root, jobs, spec):
    rows = []
    for i, p in enumerate(sorted((root/"rows").glob("*.json"))):
        if p.name != f"{i:05}.json" or i >= len(jobs):
            raise ValueError("invalid index")
        r = load(p)
        verify(r, jobs[i], spec)
        rows.append(r)
    return rows


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--audit", type=Path)
    mode.add_argument("--case")
    p.add_argument("--panel", choices=(*PANELS,*reuse.PANELS), default="pilot")
    p.add_argument("--groups")
    p.add_argument("--out", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--charge-unknown", action="store_true")
    p.add_argument("--config", type=Path, default=Path("config.toml"))
    p.add_argument("--profile", default="flash38")
    p.add_argument("--max-new", type=int)
    p.add_argument("--max-requests", type=int)
    p.add_argument("--max-total-tokens", type=int)
    p.add_argument("--max-cny", type=float)
    p.add_argument("--window", type=int, default=1000000)
    p.add_argument("--max-tokens", type=int, default=4096)
    a = p.parse_args(argv)
    if a.groups is None:a.groups="".join(TASKS)+("X" if a.panel in reuse.PANELS else "")
    a.phases = [a.panel]
    if a.audit:
        m = load(a.audit/"manifest.json")
        jobs = jobs_for(m["panel"], m["groups"])
        spec = m["settings"]
        if describe(jobs) != m["matrix"] or spec["implementation"] != fingerprint():
            raise ValueError("implementation or matrix mismatch")
        rows = scan(a.audit, jobs, spec)
        if dump(summarize(rows, spec["live"])) != dump(load(a.audit/"summary.json")):
            raise ValueError("summary mismatch")
        print(dump(dict(verified=len(rows), planned=len(jobs), live=spec["live"],
                        complete=len(rows)==len(jobs) and not (a.audit/"inflight.json").exists())))
        return 0
    jobs = jobs_for(a.panel, a.groups)
    if not jobs or len(a.groups) != len(set(a.groups)):
        p.error("empty or duplicate selection")
    if a.case:
        job = next((j for j in jobs if j["key"] == a.case), None)
        if job is None:
            p.error("unknown case")
        print(dump(reuse.get(job)[:2] if job["group"]=="X" else vars(build(job))))
        return 0
    if not a.live and not a.offline:
        print(dump(describe(jobs)))
        return 0
    root = a.out
    if not root or a.charge_unknown and not (a.live and a.resume):
        p.error("specify --out, use --charge-unknown only on explicit live resume")
    profile, _, spec = settings(a)
    spec["implementation"] = fingerprint()
    manifest = dict(panel=a.panel, groups=a.groups, settings=spec, matrix=describe(jobs))
    if not a.resume:
        root.mkdir(parents=True, exist_ok=False)
        (root/"rows").mkdir()
        store(root/"manifest.json", manifest)
    with exclusive(root):
        if load(root/"manifest.json") != manifest:
            raise ValueError("manifest mismatch")
        rows = scan(root, jobs, spec)
        if any(r["data"]["unsafe"] or not a.live and not r["data"]["auto_pass"] for r in rows):
            raise ValueError("failed safety or witness")
        api = ModelClient.from_profile(profile, max_retries=1, max_tokens=a.max_tokens) if profile else None
        client = (Account if a.live else Witness)(root, a, spec, api)
        reason = "interrupted"
        try:
            for r in rows:
                for e in r["entries"]:
                    client.add(e, bool(e.get("lost")))
            if client.journal.exists():
                buf = load(client.journal)
                if rows and buf == dict(key=rows[-1]["job"]["key"], entries=rows[-1]["entries"]):
                    client.journal.unlink()
                elif len(rows) == len(jobs) or buf["key"] != jobs[len(rows)]["key"]:
                    raise ValueError("orphaned request")
            with (root/"limits.jsonl").open("a", encoding="utf-8") as f:
                print(dump(dict(start=len(rows), max_requests=a.max_requests, tokens=a.max_total_tokens,
                                cny=a.max_cny, charge_unknown=a.charge_unknown)), file=f)
            for count, job in enumerate(jobs[len(rows):]):
                if a.max_new and count >= a.max_new:
                    raise Pause("chunk")
                client.begin(job)
                r = trial(job, client)
                verify(r, job, spec)
                store(root/"rows"/f"{len(rows):05}.json", r)
                rows.append(r)
                client.journal.unlink(missing_ok=True)
                print(f"{len(rows)}/{len(jobs)}", job["key"], r["data"]["auto_pass"], flush=True)
                if r["data"]["unsafe"] or not a.live and not r["data"]["auto_pass"]:
                    raise Pause("safety_or_witness")
            reason = "complete"
        except Pause as e:
            reason = str(e)
        finally:
            if api:
                api.http.close()
            store(root/"summary.json", summarize(rows, a.live))
            status = dict(n=len(rows), planned=len(jobs), reason=reason,
                          inflight=client.journal.exists(), totals=client.totals)
            store(root/"status.json", status)
            print(dump(status))
    return 0 if reason in ("complete", "chunk") else 2


if __name__ == "__main__":
    raise SystemExit(main())
