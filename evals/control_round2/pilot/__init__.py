"""Offline public turn preparation for the three Selfset 2.1.2 pilot cases."""

import json
from pathlib import Path

from ..accounting_pack_adapter import PackPlan
from ..selfset_core import digest

HERE = Path(__file__).resolve().parent
# SHA-256 of the canonical public projection, independent of checkout line endings.
CASES = {
    "S-N05": (HERE / "S-N05.json", "a53f07785581032626aa34fc1263ecdd81529b2db5564f935a6d5ea722bcf50e"),
    "S-L02": (HERE / "S-L02.json", "462723e28a1ec02ccc859fd97a2f884becc1f7cb54a1a6a4a22653869afab4e4"),
    "D-P02": (
        HERE.parents[1] / "cache_ab/cross-business/D-P02.json",
        "bac26cbb11d6fbaa802fe8d5d8ddf200890f34b93d6b4b6283c10938d6634659",
    ),
}


def load(case_id):
    path, expected = CASES[case_id]
    case = json.loads(path.read_bytes())
    if case["id"] != case_id or digest(case) != expected:
        raise ValueError(f"Public case changed: {case_id}")
    return PackPlan(case)


def prepare(case_id: str, turn: int, out: Path, previous: Path | None = None):
    """Project one public turn. The host supplies the previous accepted workspace."""
    plan = load(case_id)
    if not 1 <= turn <= len(plan.public_turns):
        raise ValueError("Turn out of range")
    if turn == 1 and previous is not None:
        raise ValueError("First turn must start from the fixture")
    if turn > 1 and (previous is None or not previous.is_dir() or previous.is_symlink()):
        raise ValueError("Supply a previous workspace directory")
    if previous and out.resolve().is_relative_to(previous.resolve()):
        raise ValueError("Keep the previous snapshot unchanged")

    out.mkdir(parents=True, exist_ok=False)
    _, data = plan.prepare_round(turn - 1, out / "workspace", previous)
    # Match the frozen v2.1.2 adapter without changing the historical CLI.
    scope = dict(case=case_id, round=turn, allowed_paths=data["allowed_paths"])
    prompt = data["prompt"] + "\n\nUse local tools to inspect the workspace as needed."
    prompt += "\nWrite scope: " + ", ".join(data["allowed_paths"]) + ". Keep all other files unchanged."
    (out / "prompt.txt").write_bytes(prompt.encode("utf-8"))
    (out / "scope.json").write_bytes((json.dumps(scope, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
