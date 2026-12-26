"""Exercise new generic interface with original public repo, not held-out pack."""
from types import SimpleNamespace
from .accounting_repo_run import load_fixture
from .accounting_live_run import run_trial

def main():
    f=load_fixture()
    case=dict(id="public-repo-adapter-smoke",initial=f.repo_files(8080,"Kai"),turns=[
        dict(prompt=f.REQUESTS["repo"][0],allowed_paths=["src/settings.py","deploy/site.env"],
             external_changes_before={},expected_files={"private":"DO_NOT_SEND"},
             reference_changes={"private":"DO_NOT_SEND"},test_script="DO_NOT_SEND"),
        dict(prompt=f.REQUESTS["repo"][1],allowed_paths=["src/settings.py","deploy/site.env"],
             external_changes_before={"deploy/site.env":f.repo_files(8181,"Mina")["deploy/site.env"]},
             negatives=["DO_NOT_SEND"])])
    def grade(case,n,snap,before,after):
        assert case["id"]=="public-repo-adapter-smoke"
        assert all(b"DO_NOT_SEND" not in x for x in before.values())
        return f.check("repo",snap,n+1)
    a=SimpleNamespace(live=False,confirm_live=False,endpoint=None,kind="pack",
        system="tea",arm="product-native",model="tea-offline",max_requests=60,
        max_total_tokens=1000000,max_cost="100",price_input="8",price_cached="2",
        price_output="27",trial_timeout=600)
    r=run_trial(a,case=case,grader=grade,synthetic_fixture="repo")
    assert r["passed"] and r["meter"]["real_api_calls"]==0
    return 0
if __name__=="__main__":raise SystemExit(main())
