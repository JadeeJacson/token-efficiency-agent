"""Offline regression on the archived runs and isolated metric edge cases."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import unittest

from analysis.r3_diagnostics import compare, comparisons, diagnose, read_runs, render

ROOT = Path(__file__).resolve().parents[1] / "eval-runs" / "scale-r3-live-20261217"
DIGESTS = {
    "live": "798360da95bbaf15bdbbd0a7b730251cee6f4b167e3c7b693b46164cef8d010a",
    "extended": "3f4f65bb793f09bf718fa0250a7b009f5cf26dbc80f598fa151b6353ea9e946a",
}


class DiagnosticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.paths = [ROOT / f"scale-r3-{key}-20261217.zip" for key in DIGESTS]
        cls.rows = list(read_runs(cls.paths))

    def test_original_archives(self):
        for path, expected in zip(self.paths, DIGESTS.values()):
            self.assertEqual(sha256(path.read_bytes()).hexdigest(), expected)

    def test_dimensions(self):
        dims = [diagnose(row) for row in self.rows]
        self.assertEqual(len(dims), 343)
        self.assertEqual([item.count(True) for item in zip(*dims)], [317, 329, 324, 329, 42])
        self.assertEqual([item.count(None) for item in zip(*dims)], [6, 6, 6, 6, 293])
        for strict, *flags in dims:
            if strict is not None:
                self.assertEqual(strict, all(flag for flag in flags if flag is not None))

    def test_diagnostic_independence(self):
        unknown_tool = next(row for row in self.rows if not row["checks"]["known_tools"])
        self.assertEqual(diagnose(unknown_tool)[:4], (False, True, False, True))
        milestone = next(row for row in self.rows if row["checks"].get("milestones") is False)
        self.assertEqual(diagnose(milestone), (False, True, True, True, False))

    def test_pairing_and_cost(self):
        groups = dict(comparisons(self.rows))
        self.assertEqual(sum(item["n"] for item in groups.values()), 231)
        self.assertEqual(sum(item["both"] for item in groups.values()), 208)
        group = groups["code + log", "4–8K", "indexed"]
        self.assertEqual(group["cheaper"], 10)
        self.assertAlmostEqual(group["total_cost"], -0.478, places=3)
        self.assertGreater(group["elapsed"], 0)
        self.assertNotIn(("state", "512K", "mask"), groups)

    def test_missing_cost_and_no_success(self):
        def row(cost, passed):
            return dict(cost=cost, passed=passed, tokens={"total": 10}, ms=1, requests=1)

        good = row(1, True)
        failed = row(3, False)
        pair = compare([(good, good), (good, failed)])
        self.assertEqual(pair["total_cost"], 0)
        self.assertEqual(pair["success_cost"], 3)
        self.assertEqual(pair["lost"], 1)
        self.assertIsNone(compare([(good, failed)])["success_cost"])
        self.assertIsNone(compare([(good, row(None, True))])["total_cost"])
        self.assertIsNone(compare([(row(0, True), good)])["typical"])

    def test_duplicate_and_unknown(self):
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            list(read_runs([self.paths[0]] * 2))
        item = deepcopy(next(row for row in self.rows if row["passed"]))
        item["checks"]["new_unknown"] = False
        with self.assertRaisesRegex(ValueError, "Unmapped"):
            diagnose(item)

    def test_reproducible(self):
        items = deepcopy(self.rows)
        actual = render(items)
        self.assertEqual(actual, (ROOT / "diagnostics.html").read_text(encoding="utf8"))
        self.assertEqual(self.rows, items)
