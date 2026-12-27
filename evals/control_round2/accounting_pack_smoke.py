"""Exercise new generic interface with original public repo, not held-out pack."""

from types import SimpleNamespace
from .accounting_repo_run import load_fixture
from .accounting_live_run import run_trial


def main():
    fixture = load_fixture()
    case = dict(
        id="public-repo-adapter-smoke",
        initial=fixture.repo_files(8080, "Kai"),
        turns=[
            dict(
                prompt=fixture.REQUESTS["repo"][0],
                allowed_paths=["src/settings.py", "deploy/site.env"],
                external_changes_before={},
                expected_files={"private": "DO_NOT_SEND"},
                reference_changes={"private": "DO_NOT_SEND"},
                test_script="DO_NOT_SEND",
            ),
            dict(
                prompt=fixture.REQUESTS["repo"][1],
                allowed_paths=["src/settings.py", "deploy/site.env"],
                external_changes_before={
                    "deploy/site.env": fixture.repo_files(8181, "Mina")["deploy/site.env"]
                },
                negatives=["DO_NOT_SEND"],
            ),
        ],
    )

    def grade(case, turn_index, snap, before, after):
        assert case["id"] == "public-repo-adapter-smoke"
        assert all(b"DO_NOT_SEND" not in content for content in before.values())
        return fixture.check("repo", snap, turn_index + 1)

    args = SimpleNamespace(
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
    row = run_trial(args, case=case, grader=grade, synthetic_fixture="repo")
    assert row["passed"] and row["meter"]["real_api_calls"] == 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
