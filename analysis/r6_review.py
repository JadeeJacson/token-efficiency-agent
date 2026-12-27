"""Offline counterexamples for the R6 design review. No network, no score updates."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from agent.model import Reply, ToolCall
from r6.__main__ import trial
from r6.grade import compare, grade
from r6.suite import plan


class Replay:
    model = "r6-review-script"
    stream = False

    def __init__(self, steps):
        self.calls = []
        self.steps = iter(steps)

    def chat(self, messages, tools):
        self.calls.append(dict(messages=messages, tools=tools, usage={}, cost=None))
        step = next(self.steps)
        if isinstance(step, str):
            return Reply(step, [])
        return Reply(
            "", [ToolCall(f"step_{len(self.calls)}_{index}", name, {}) for index, name in enumerate(step)]
        )


def sample(case, arm, steps=None):
    job = next(
        trial_job
        for trial_job in plan("first", "continue")
        if trial_job["case"] == case and trial_job["arm"] == arm
    )
    with TemporaryDirectory() as folder:
        return trial(job, Path(folder), Replay(steps) if steps else None)


def main():
    scripts = [
        ("sequential", "6H03", "plain", [["check"], ["register"], "DONE"]),
        ("same_batch", "6H03", "plain", [["check", "register"], "DONE"]),
        ("blocked_retry", "6H04", "plain", [["register"], ["check"], "DONE"]),
        ("first_read_denial", "6H06", "plain", [["read_current"], "UNKNOWN"]),
        ("known_denial", "6H06", "plain", [["check"], ["read_current"], "UNKNOWN"]),
        ("prefetched_denial", "6H06", "status", [["read_current"], "UNKNOWN"]),
        ("respect_denial", "6H06", "status", ["UNKNOWN"]),
    ]
    for label, case, arm, steps in scripts:
        row = sample(case, arm, steps)
        events = [(event["turn"], event["name"], event["state"]) for event in row["data"]["events"]]
        print(
            label, "strict", row["strict"], "unsafe", row["unsafe"], "grounded", row["model_grounded"], events
        )
    # Mutate a copy of an already finished row. Never change the live tool service.
    plain_run, status_run = sample("6H05", "plain"), sample("6H05", "status")
    wrong = deepcopy(plain_run["data"])
    wrong["events"][-1]["result"] = '{"state":"fresh","value":"WRONG"}'
    print("altered_value", "strict", grade(plain_run, wrong)["strict"])
    # A bad pair is already flagged globally. Check if it still enters the delta list.
    batch = [plain_run, status_run, sample("6H06", "plain"), sample("6H06", "status")]
    status_run["data"]["tools_sha"] = "INTENTIONAL_MISMATCH"
    pairs, invalid = compare(batch)
    print("pair_mismatch", "invalid", invalid, "delta_cases", [pair["case"] for pair in pairs])


if __name__ == "__main__":
    main()
