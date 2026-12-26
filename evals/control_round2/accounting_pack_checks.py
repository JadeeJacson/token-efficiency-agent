"""Projection tests, no real calls."""

from pathlib import Path
from tempfile import TemporaryDirectory
import json, unittest
from .accounting_pack_adapter import PackPlan, apply, public_files, changed
from .accounting_public_paths import safe_rel


def sample():
    return dict(
        id="test",
        initial={"story.md": "first\r\n"},
        turns=[
            dict(
                prompt="first public",
                allowed_paths=["story.md"],
                external_changes_before={},
                reference_changes={"story.md": "HIDDEN_REFERENCE"},
                expected_files={"story.md": "HIDDEN_EXPECTED"},
                test_script="HIDDEN_SCRIPT",
                negatives=["HIDDEN_NEG"],
            ),
            dict(
                prompt="future prompt",
                allowed_paths=["story.md"],
                external_changes_before={"external.txt": "future input"},
                reference_changes={"story.md": "HIDDEN_REFERENCE2"},
            ),
        ],
        grading_notes="HIDDEN_NOTES",
    )


class PackChecks(unittest.TestCase):
    def test_only_public_and_current_turn(self):
        plan = PackPlan(sample())
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state, payload = plan.prepare_round(0, root / "first")
            raw = json.dumps(payload)
            self.assertEqual(set(payload), {"prompt", "allowed_paths", "files"})
            self.assertNotIn("HIDDEN", raw)
            self.assertNotIn("future", raw)
            self.assertEqual(state["story.md"], b"first\r\n")
            apply(root / "first", {"story.md": b"participant edit"})
            state, payload = plan.prepare_round(1, root / "second", root / "first")
            self.assertEqual(state["story.md"], b"participant edit")
            self.assertEqual(set(payload["files"]), {"external.txt"})
            self.assertNotIn("HIDDEN", json.dumps(payload))

    def test_bad_paths(self):
        for path in ("../x", "/tmp/x", "C:/x", "x\\y", ".git/secret", "CON.txt", "a//b", "a.", "a/../b"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                safe_rel(path)

    def test_case_collision(self):
        with self.assertRaises(ValueError):
            public_files({"A.txt": "a", "a.txt": "b"})

    def test_diff_add_delete(self):
        self.assertEqual(changed({"a": b"x", "b": b"y"}, {"a": b"z", "c": b"v"}), {"a", "b", "c"})


if __name__ == "__main__":
    unittest.main()
