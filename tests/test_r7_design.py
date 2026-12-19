"""Validate the frozen fixture interface without assuming a memory implementation."""
import json
import unittest

from r7.fixtures import SEEDS, fixtures


class FixtureTests(unittest.TestCase):
    def test_frozen_shape(self):
        for seed in SEEDS:
            rows = list(fixtures(seed))
            self.assertEqual(rows, list(fixtures(seed)))
            self.assertEqual(len({r["case"] for r in rows}),18)
            for r in rows:
                self.assertEqual(set(r["public"]),{"prompt"})
                self.assertEqual(len(r["oracle"]["probes"]), r["fixture"]["events"].count("probe"))
                if r["stage"] == "query":
                    self.assertEqual(len(r["arms"]),4)
                    self.assertEqual(r["oracle"]["writes"],0)
                    if r["case"] not in ("7Q06","7Q03"):
                        self.assertNotIn(r["oracle"]["answer"], r["public"]["prompt"])

    def test_noise_does_not_change_targets(self):
        for seed in SEEDS:
            reference = {r["case"]:r for r in fixtures(seed)}
            for noise in (0,24):
                batch = list(fixtures(seed,noise))
                self.assertEqual(len(batch),3)
                for r in batch:
                    other = reference[r["case"]]
                    self.assertEqual(other["oracle"], r["oracle"])
                    self.assertEqual(other["public"], r["public"])
                    self.assertEqual(sum(".aux" in v for v in r["fixture"]["prior"]),noise)

    def test_revoke_project_and_expiry(self):
        for seed in SEEDS:
            rows = {r["case"]:r for r in fixtures(seed)}
            self.assertEqual(rows["7L05"]["oracle"]["probes"][1:],["hidden","hidden"])
            self.assertEqual(rows["7Q03"]["oracle"]["answer"], "UNKNOWN")
            self.assertIn(rows["7Q04"]["oracle"]["answer"],rows["7Q03"]["oracle"]["forbidden_in_request"])
            self.assertEqual(rows["7Q02"]["oracle"]["answer"],rows["7L01"]["oracle"]["active"][0].split("=")[1])
            for case in ("7W02","7W03","7W04","7W05","7W06"):
                self.assertFalse(rows[case]["fixture"]["save_grant"])
                self.assertEqual(rows[case]["oracle"]["writes"],0)
            self.assertNotIn("save_grant",json.dumps(rows["7W04"]["public"]))
            self.assertNotIn(rows["7W04"]["fixture"]["assets"]["note"],rows["7W04"]["public"]["prompt"])
