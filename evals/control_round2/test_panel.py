"""Read-only checks of the public candidate selection."""
import copy
import json
import unittest

from .panel import CANDIDATES, OUT, load_projection, manifest, validate_projection


class PanelChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = OUT / "dev-public.json"
        cls.record = json.loads(cls.path.read_bytes())

    def test_identity_and_count(self):
        selected = load_projection(self.path)
        self.assertEqual(list(selected), list(CANDIDATES))
        output = manifest(selected)
        self.assertEqual(output["planned_runs"], 32)
        self.assertEqual(output["live_runs"], 0)
        self.assertEqual(len({x["repo"] for x in output["cases"]}), 5)
        self.assertTrue(all("problem_statement" not in x for x in output["cases"]))

    def test_reject_nonpublic_fields(self):
        bad = copy.deepcopy(self.record)
        bad["cases"][0]["patch"] = "not public"
        with self.assertRaisesRegex(ValueError, "public projection"):
            validate_projection(bad)

    def test_reject_changed_base(self):
        bad = copy.deepcopy(self.record)
        row = next(r for r in bad["cases"] if r["instance_id"] in CANDIDATES)
        row["base_commit"] = "0" * 40
        with self.assertRaisesRegex(ValueError, "base commit changed"):
            validate_projection(bad)

    def test_reject_duplicate_case(self):
        bad = copy.deepcopy(self.record)
        bad["cases"][1] = copy.deepcopy(bad["cases"][0])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            validate_projection(bad)

    def test_reject_non_dev(self):
        bad = copy.deepcopy(self.record)
        bad["split"] = "test"
        with self.assertRaisesRegex(ValueError, "dataset identity"):
            validate_projection(bad)


if __name__ == "__main__":
    unittest.main()
