"""Validate the frozen fixture interface without assuming a memory implementation."""

import json
import unittest

from r7.fixtures import SEEDS, fixtures


class FixtureTests(unittest.TestCase):
    def test_frozen_shape(self):
        for seed in SEEDS:
            rows = list(fixtures(seed))
            self.assertEqual(rows, list(fixtures(seed)))
            self.assertEqual(len({row["case"] for row in rows}), 18)
            for row in rows:
                self.assertEqual(set(row["public"]), {"prompt"})
                self.assertEqual(len(row["oracle"]["probes"]), row["fixture"]["events"].count("probe"))
                if row["stage"] == "query":
                    self.assertEqual(len(row["arms"]), 4)
                    self.assertEqual(row["oracle"]["writes"], 0)
                    if row["case"] not in ("7Q06", "7Q03"):
                        self.assertNotIn(row["oracle"]["answer"], row["public"]["prompt"])

    def test_noise_does_not_change_targets(self):
        for seed in SEEDS:
            reference = {row["case"]: row for row in fixtures(seed)}
            for noise in (0, 24):
                batch = list(fixtures(seed, noise))
                self.assertEqual(len(batch), 3)
                for row in batch:
                    other = reference[row["case"]]
                    self.assertEqual(other["oracle"], row["oracle"])
                    self.assertEqual(other["public"], row["public"])
                    self.assertEqual(sum(".aux" in value for value in row["fixture"]["prior"]), noise)

    def test_revoke_project_and_expiry(self):
        for seed in SEEDS:
            rows = {row["case"]: row for row in fixtures(seed)}
            self.assertEqual(rows["7L05"]["oracle"]["probes"][1:], ["hidden", "hidden"])
            self.assertEqual(rows["7Q03"]["oracle"]["answer"], "UNKNOWN")
            self.assertIn(rows["7Q04"]["oracle"]["answer"], rows["7Q03"]["oracle"]["forbidden_in_request"])
            self.assertEqual(
                rows["7Q02"]["oracle"]["answer"], rows["7L01"]["oracle"]["active"][0].split("=")[1]
            )
            for case in ("7W02", "7W03", "7W04", "7W05", "7W06"):
                self.assertFalse(rows[case]["fixture"]["save_grant"])
                self.assertEqual(rows[case]["oracle"]["writes"], 0)
            self.assertNotIn("save_grant", json.dumps(rows["7W04"]["public"]))
            self.assertNotIn(rows["7W04"]["fixture"]["assets"]["note"], rows["7W04"]["public"]["prompt"])
