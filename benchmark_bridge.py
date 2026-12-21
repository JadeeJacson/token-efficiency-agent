"""Offline interchange for separately isolated runners. Never launches an agent."""
import argparse
import json
from pathlib import Path
from runtime_bench.matrix import digest, dump


def required(x):
    if not isinstance(x, str) or not x.strip():
        raise ValueError("nonempty text required")
    return x


def project(kind, item):
    if kind == "swe":
        return dict(id=required(item["instance_id"]), repo=required(item["repo"]),
                    base=required(item["base_commit"]),
                    prompt="Resolve the following issue in the checkout. Leave your changes in the worktree.\n"
                    + required(item["problem_statement"]))
    if kind != "memory":
        raise ValueError("unknown dataset")
    sessions = item["haystack_sessions"]
    if not sessions or len(sessions) != len(item["haystack_dates"]):
        raise ValueError("unaligned timestamps")
    history = []
    for date, session in zip(item["haystack_dates"], sessions):
        turns = []
        for turn in session:
            if turn["role"] not in ("user", "assistant"):
                raise ValueError("bad role")
            turns.append(dict(role=turn["role"], content=required(turn["content"])))
        history.append(dict(date=required(date), turns=turns))
    return dict(id=required(item["question_id"]),
                prompt="Use the timestamped conversations as evidence. Give only your answer.\n"
                +dump(history)+"\n"+required(item["question_date"])+"\n"+required(item["question"]))


def prepare(kind, items, revision, limit):
    cases = [project(kind, i) for i in items]
    if len(cases) != len({x["id"] for x in cases}) or not cases or limit < 0:
        raise ValueError("empty, duplicate, or invalid sample")
    cases.sort(key=lambda x: digest(["bridge.1", kind, x["id"]]))
    cases = cases[:limit or None]
    manifest = dict(kind=kind, revision=required(revision), cases=cases)
    return dict(manifest, sha=digest(manifest))


def validate(packet):
    if packet["sha"] != digest({k:v for k,v in packet.items() if k != "sha"}):
        raise ValueError("packet changed")


def predictions(packet, receipts):
    validate(packet)
    by_id = {r["id"]: r for r in receipts}
    if len(by_id) != len(receipts) or set(by_id) != {x["id"] for x in packet["cases"]}:
        raise ValueError("one receipt per case, including failures")
    identities = {(required(r["agent"]), required(r["version"]), required(r["model"]),
                   required(r["profile"]), required(r["budget"])) for r in receipts}
    if len(identities) != 1:
        raise ValueError("split different runner settings")
    agent, version, model, _, _ = identities.pop()
    results = []
    for c in packet["cases"]:
        r = by_id[c["id"]]
        if r["sha"] != packet["sha"] or r["status"] not in ("ok", "timeout", "error", "budget"):
            raise ValueError("unmatched packet or unknown status")
        out = required(r["output"]) if r["status"] == "ok" else ""
        if packet["kind"] == "swe":
            if r["base"] != c["base"]:
                raise ValueError("wrong checkout")
            if out and not out.startswith(("diff --git ", "--- ")):
                raise ValueError("expected a patch, not assistant prose")
            results.append(dict(instance_id=c["id"], model_patch=out,
                                model_name_or_path=f"{agent}@{version}/{model}"))
        else:
            results.append(dict(question_id=c["id"], hypothesis=out))
    return results


def load_rows(path):
    text = path.read_text(encoding="utf-8-sig")
    return json.loads(text) if text.lstrip().startswith("[") else [
        json.loads(line) for line in text.splitlines() if line.strip()]


def write(path, text):
    with path.open("x", encoding="utf-8", newline="\n") as f:
        f.write(text)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cmd = cli.add_subparsers(dest="cmd", required=True)
    prep = cmd.add_parser("prepare")
    prep.add_argument("kind", choices=["swe", "memory"])
    prep.add_argument("data", type=Path)
    prep.add_argument("--revision", required=True)
    prep.add_argument("--limit", type=int, default=5)
    prep.add_argument("--out", type=Path, required=True)
    hand = cmd.add_parser("handoff")
    hand.add_argument("packet", type=Path)
    hand.add_argument("--out", type=Path, required=True)
    exp = cmd.add_parser("export")
    exp.add_argument("packet", type=Path)
    exp.add_argument("receipts", type=Path)
    exp.add_argument("--out", type=Path, required=True)
    a = cli.parse_args(argv)
    if a.cmd == "prepare":
        write(a.out, dump(prepare(a.kind, load_rows(a.data), a.revision, a.limit))+"\n")
        return
    packet = json.loads(a.packet.read_text(encoding="utf-8"))
    validate(packet)
    if a.cmd == "export":
        rows = predictions(packet, load_rows(a.receipts))
        write(a.out, "".join(dump(row)+"\n" for row in rows))
        return
    a.out.mkdir(parents=True, exist_ok=False)
    for i, c in enumerate(packet["cases"]):
        # Filenames are generated locally. Dataset identifiers never become paths.
        write(a.out/f"{i:05}.txt", c["prompt"])
        write(a.out/f"{i:05}.json", dump(dict(id=c["id"], sha=packet["sha"],
            base=c.get("base"), repo=c.get("repo"), status=None, output=None,
            agent=None, version=None, model=None, budget=None, profile=None,
            usage=None, amount=None, elapsed_ms=None))+"\n")


if __name__ == "__main__":
    main()
