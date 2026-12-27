"""Native PR #3 interface smoke without a model API. Run with PR #3 repo on PYTHONPATH."""

import argparse, json, re, tempfile, tomllib
from pathlib import Path
from agent.model import Reply, ToolCall
from evals.matrix import trial
from evals.tasks import load_cases
from lab.cases import cases
from lab.options import resolve

ROOT = Path(__file__).resolve().parent


class Probe:
    model = "m05-interface-smoke"

    def __init__(self, filename, findable):
        self.filename = filename
        self.findable = findable
        self.snapshots = []

    def chat(self, messages, tools):
        self.snapshots.append((list(messages), list(tools)))
        if len(self.snapshots) == 1:
            return Reply("", [ToolCall("r", "read", {"path": self.filename})])
        if self.findable and len(self.snapshots) == 2:
            lines = messages[-1]["content"].splitlines()
            hit = [re.search(r"\bcode=(E\d+)$", line) for line in lines if "=failure code=" in line]
            hit = [match[1] for match in hit if match]
            if len(hit) == 1:
                body = json.dumps({"status": "ok", "answer": {"code": hit[0]}})
                return Reply("", [ToolCall("w", "write", {"path": "report.json", "content": body})])
        return Reply("离线接口检查", [], finish_reason="stop")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    dest = args.out
    ds = ROOT / "dev.jsonl"
    dev = cases(str(ds), 2)
    pilot_ids = set(json.loads((ROOT / "pilot_ids.json").read_text(encoding="utf-8")))
    pilot = [case for case in dev if case["id"] in pilot_ids]
    assert (len(dev), len(pilot)) == (16, 6)
    assert len(load_cases(ds)) == len(dev)
    opts = tomllib.loads((ROOT / "matrix_pr3.toml").read_text(encoding="utf-8"))["variants"]
    for task in pilot:
        short = task["group"] == "m05-short"
        name = next(iter(task["files"]))
        for label, settings in opts.items():
            probe = Probe(name, short)
            folder = dest / "native-smoke" / label
            row = trial(probe, task, resolve("base", settings), 1, folder)
            assert row["passed"] is short, (label, task["id"], row["checks"], row.get("error"))
            assert (folder / row["trace"]).is_file() and (folder / row["outcome"]).is_file()
            msg, tools = probe.snapshots[1]
            text = [message["content"] for message in msg if message.get("tool_call_id") == "r"][0]
            names = {tool["function"]["name"] for tool in tools}
            assert ("fetch" in names) == (label in ("page", "search"))
            assert ("search_result" in names) == (label == "search")
            if label != "full":
                assert len(text) <= 1600
            elif not short:
                assert len(text) > 1600
    print(
        "PASS: 16 public development cases load in PR #3; 24 native scripted trials (6×4), trace/outcome, separate-batch read-before-write and final report scoring"
    )
    print(
        "These trials only test interfaces and first-delivery limits; not H, paid inference, or strategy quality."
    )


if __name__ == "__main__":
    main()
