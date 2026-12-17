"""R4 frozen data checks, public metrics only."""
from collections import Counter
import hashlib
import unittest

from analysis.r4_baseline import CSV, check, load
from r4.audit import describe


class FrozenBaseline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = load()
        cls.groups = check(cls.rows)

    def test_public_snapshot(self):
        digest = hashlib.sha256(CSV.read_text(encoding="utf8").encode()).hexdigest()
        self.assertEqual(digest, "71d1cc9c3e449ec24efa4a72b7daee079e91572f3633231c1ba327d2bde5b707")
        valid = [r for r in self.rows if r["valid"]]
        self.assertEqual((len(self.rows), len(valid)), (1020, 1018))
        self.assertEqual(sum(r["passed"] for r in valid), 934)
        self.assertEqual(sum(r["paired"] for r in valid), 682)
        self.assertEqual(sum(r["total"] for r in valid), 47662545)
        self.assertAlmostEqual(sum(r["cost"] for r in valid), 21.4221885)
        self.assertEqual(Counter(r["stage"] for r in self.rows if not r["valid"]), {"state": 1, "joint": 1})

    def test_holdout_claims(self):
        for size, wins in ((2, 1), (8, 24)):
            cells = [g for g in self.groups.values() if g["full"]["k"] == size]
            self.assertEqual(len(cells), 24)
            self.assertEqual(sum(g["adaptive"]["cost"] < g["full"]["cost"] for g in cells), wins)
        for base, delta in (("full", -.4213), ("fixed", -.0289)):
            stats = describe([(g[base], g["adaptive"]) for g in self.groups.values()])
            self.assertEqual(stats["arm_ok"], 48)
            self.assertEqual(stats["inputs"], 12)
            self.assertAlmostEqual(stats["success_cost"], delta, places=4)
            lo, hi = stats["ci95"]["success_cost"]
            self.assertLess(lo, 0)
            self.assertEqual(hi > 0, base == "fixed")

    def test_reject_price_drift(self):
        with self.assertRaisesRegex(ValueError, "计价不符"):
            check([dict(self.rows[0], cost=0), *self.rows[1:]])
