import unittest
from types import SimpleNamespace
from .accounting_live_run import run_trial, validate_runtime


def config(**kw):
    settings = dict(
        live=False,
        confirm_live=False,
        endpoint=None,
        kind="pack",
        system="tea",
        arm="product-native",
        model="tea-offline",
        max_requests=60,
        max_total_tokens=1000000,
        max_cost="100",
        price_input="8",
        price_cached="2",
        price_output="27",
        trial_timeout=600,
    )
    settings.update(kw)
    return SimpleNamespace(**settings)


class RuntimeGuards(unittest.TestCase):
    def test_offline(self):
        validate_runtime(config())
        for kw in (
            dict(endpoint="https://example.invalid/chat/completions"),
            dict(confirm_live=True),
            dict(model="other"),
            dict(max_requests=True),
            dict(max_total_tokens=130047),
            dict(price_output="NaN"),
            dict(kind="slides"),
            dict(arm="strict"),
        ):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                validate_runtime(config(**kw))

    def test_live(self):
        def live(**kw):
            base = dict(
                live=True,
                confirm_live=True,
                endpoint="https://example.invalid/v1/chat/completions",
                model="test",
            )
            base.update(kw)
            return config(**base)

        validate_runtime(live())
        for kw in (
            dict(confirm_live=False),
            dict(endpoint="http://example.invalid/chat/completions"),
            dict(endpoint="https://secret@example.invalid/chat/completions"),
            dict(endpoint="https://example.invalid:99999/chat/completions"),
            dict(endpoint="https://example.invalid/chat/completions?q=x"),
            dict(endpoint="https://example.invalid/other"),
            dict(price_input="0", price_cached="0", price_output="0"),
        ):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                validate_runtime(live(**kw))

    def test_expected_reply_gated_before_docker(self):
        with self.assertRaisesRegex(ValueError, "expected_reply unsupported"):
            run_trial(config(), case=dict(id="reply", initial={}, turns=[dict(expected_reply="x")]))

    def test_private_case_and_synthetic_opt_in(self):
        with self.assertRaises(ValueError):
            run_trial(config())
        with self.assertRaises(ValueError):
            run_trial(
                config(
                    live=True,
                    confirm_live=True,
                    endpoint="https://example.invalid/chat/completions",
                    model="x",
                ),
                case={},
                synthetic_fixture="repo",
            )


if __name__ == "__main__":
    unittest.main()
