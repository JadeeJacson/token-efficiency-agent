"""Read-only checks of the public candidate selection."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import panel


class PanelChecks(unittest.TestCase):
    def setUp(self):
        candidates = [
            dict(
                instance_id=case,
                repo=case.split("__")[0],
                base_commit=base,
                problem_statement="Candidate issue",
            )
            for case, base in panel.CANDIDATES.items()
        ]
        other_cases = [
            dict(
                instance_id=f"other-{index}",
                repo="example/other",
                base_commit="a" * 40,
                problem_statement="Unselected issue",
            )
            for index in range(18)
        ]
        self.record = dict(
            dataset=panel.DATASET,
            revision=panel.REVISION,
            source_sha256=panel.DEV_SHA256,
            split="dev",
            cases=candidates + other_cases,
        )

    def test_identity_and_count(self):
        raw = json.dumps(self.record).encode("utf8")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "dev-public.json"
            path.write_bytes(raw)
            with patch.object(panel, "PROJECTION_SHA256", sha256(raw).hexdigest()):
                selected = panel.load_projection(path)
                path.write_bytes(raw + b"\n")
                with self.assertRaisesRegex(ValueError, "projection digest"):
                    panel.load_projection(path)
        self.assertEqual(list(selected), list(panel.CANDIDATES))
        output = panel.manifest(selected)
        self.assertEqual(output["planned_runs"], 32)
        self.assertEqual(output["live_runs"], 0)
        self.assertEqual(len({case["repo"] for case in output["cases"]}), 5)
        self.assertTrue(all("problem_statement" not in case for case in output["cases"]))

    def test_reject_nonpublic_fields(self):
        self.record["cases"][0]["patch"] = "not public"
        with self.assertRaisesRegex(ValueError, "public projection"):
            panel.validate_projection(self.record)

    def test_reject_changed_base(self):
        self.record["cases"][0]["base_commit"] = "0" * 40
        with self.assertRaisesRegex(ValueError, "base commit changed"):
            panel.validate_projection(self.record)

    def test_reject_duplicate_case(self):
        self.record["cases"][1] = dict(self.record["cases"][0])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            panel.validate_projection(self.record)

    def test_reject_non_dev(self):
        self.record["split"] = "test"
        with self.assertRaisesRegex(ValueError, "dataset identity"):
            panel.validate_projection(self.record)


if __name__ == "__main__":
    unittest.main()
