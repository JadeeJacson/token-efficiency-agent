"""Check turn delivery without access to the private bank or a model."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from evals.control_round2.accounting_pack_adapter import read_workspace
from evals.control_round2.pilot import CASES, prepare


class PilotTests(unittest.TestCase):
    def test_public_projections_and_updates(self):
        counts = {"S-N05": 2, "S-L02": 2, "D-P02": 7}
        self.assertEqual(set(CASES), set(counts))
        for case_id, count in counts.items():
            with self.subTest(case=case_id), TemporaryDirectory() as tmp:
                case = json.loads(CASES[case_id][0].read_bytes())
                self.assertEqual(set(case), {"id", "initial", "turns"})
                self.assertEqual(len(case["turns"]), count)
                state = dict(case["initial"])
                previous = None
                for index, turn in enumerate(case["turns"], 1):
                    self.assertEqual(set(turn), {"prompt", "allowed_paths", "external_changes_before"})
                    state.update(turn["external_changes_before"])
                    out = Path(tmp) / str(index)
                    prepare(case_id, index, out, previous)
                    self.assertEqual(
                        {file_path.name for file_path in out.iterdir()},
                        {"prompt.txt", "scope.json", "workspace"},
                    )
                    scope = json.loads((out / "scope.json").read_bytes())
                    self.assertEqual(
                        scope, dict(case=case_id, round=index, allowed_paths=turn["allowed_paths"])
                    )
                    expected = (
                        turn["prompt"]
                        + "\n\nUse local tools to inspect the workspace as needed."
                        + "\nWrite scope: "
                        + ", ".join(turn["allowed_paths"])
                        + ". Keep all other files unchanged."
                    )
                    self.assertEqual((out / "prompt.txt").read_bytes(), expected.encode())
                    previous = out / "workspace"
                    self.assertEqual(
                        read_workspace(previous), {key: value.encode() for key, value in state.items()}
                    )
                    # Simulate a participant edit to distinguish carry-over from a reset.
                    path = turn["allowed_paths"][0]
                    state[path] = f"edit at {index}"
                    (previous / path).write_bytes(state[path].encode())

    def test_invalid_turns_and_snapshot_reuse(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "public"
            for turn in (0, 2, 8):
                with self.assertRaises(ValueError):
                    prepare("D-P02", turn, out)
            self.assertFalse(out.exists())
            prepare("D-P02", 1, out)
            with self.assertRaises(FileExistsError):
                prepare("D-P02", 1, out)
            previous = out / "workspace"
            with self.assertRaises(ValueError):
                prepare("D-P02", 2, previous / "nested", previous)
            with self.assertRaises(ValueError):
                prepare("D-P02", 1, out / "new", previous)
