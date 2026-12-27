import unittest
from types import SimpleNamespace
from .scoring_calibrate import statuses, GradingContainers


class GradingGate(unittest.TestCase):
    def setUp(self):
        self.spec = SimpleNamespace(FAIL_TO_PASS=["f"], PASS_TO_PASS=["p"])

    def test_baseline(self):
        self.assertTrue(
            statuses(
                self.spec,
                {"f": "FAILED", "p": "PASSED"},
                True,
                {"resolved": False, "patch_successfully_applied": True},
                True,
            )[0]
        )

    def test_gold(self):
        self.assertTrue(
            statuses(
                self.spec,
                {"f": "PASSED", "p": "PASSED"},
                True,
                {"resolved": True, "patch_successfully_applied": True},
                False,
            )[0]
        )

    def test_missing_is_not_failure(self):
        self.assertFalse(
            statuses(
                self.spec,
                {"p": "PASSED"},
                True,
                {"resolved": False, "patch_successfully_applied": True},
                True,
            )[0]
        )

    def test_regression_is_not_gold(self):
        self.assertFalse(
            statuses(
                self.spec,
                {"f": "PASSED", "p": "FAILED"},
                True,
                {"resolved": True, "patch_successfully_applied": True},
                False,
            )[0]
        )

    def test_error_does_not_validate_baseline(self):
        self.assertFalse(
            statuses(
                self.spec,
                {"f": "ERROR", "p": "PASSED"},
                True,
                {"resolved": False, "patch_successfully_applied": True},
                True,
            )[0]
        )

    def test_no_parse(self):
        self.assertFalse(
            statuses(
                self.spec,
                {"f": "FAILED", "p": "PASSED"},
                False,
                {"resolved": False, "patch_successfully_applied": True},
                True,
            )[0]
        )

    def test_container_isolation(self):
        fake = SimpleNamespace(create=lambda **kw: kw)
        containers = GradingContainers(fake)
        args = containers.create(image="test", cap_add=[])
        self.assertEqual(args["network_mode"], "none")
        self.assertEqual(args["cap_drop"], ["ALL"])
        self.assertEqual(args["mem_limit"], "3g")
        self.assertEqual(args["pids_limit"], 180)

    def test_container_refuses_mount_or_cap(self):
        containers = GradingContainers(SimpleNamespace(create=lambda **kw: kw))
        for kwargs in ({"volumes": {}}, {"network_mode": "host"}, {"cap_add": ["SYS_ADMIN"]}):
            with self.assertRaises(ValueError):
                containers.create(**kwargs)


if __name__ == "__main__":
    unittest.main()
