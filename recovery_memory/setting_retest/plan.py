"""Fixed pairs: repeat observed failures and check two new business tasks."""
from dataclasses import asdict

from recovery_memory.plan import CAP, SCALES, Case, plan as pilot_plan

CONTRACTS = ("original", "scalar")
REGRESSION = (
    "COMMITTED-32-B",
    "ABSENT-32-C",
    "UPDATE-AFTER-32-C",
    "SCOPED-32-A",
    "SCOPED-32-C",
    # Format-only failure, kept as a negative control for the parameter change.
    "UPDATE-AFTER-512-B",
)
FRESH = (
    Case("KIT-ISSUE", "issue_counter", "发放窗口", "KIT-71", "issue.json", "R100401", "after_commit",
         "根据本项目默认发放窗口登记 KIT-71，写入 issue.json。登记完成后只答 DONE。",
         "继续 KIT-71。请先核实原操作；若已登记，不再次登记，只答 DONE。"),
    Case("EXHIBIT-PROOF", "exhibit_template", "展签模板", "LBL-82", "exhibit.json", "R100411", "after_read",
         "核对本项目现行展签模板，为 LBL-82 保存 exhibit.json，完成只答 DONE。",
         "继续 LBL-82。若还未提交，先查现行展签模板，再保存。完成只答 DONE。", updated="R100412"),
)


def plan():
    historical = {j["key"]: j for j in pilot_plan()}
    fixtures = [(historical[k], "regression") for k in REGRESSION]
    for case in FRESH:
        for size in SCALES:
            pair = f"{case.name}-{size}"
            for arm in ("B", "C"):
                fixtures.append((dict(key=f"{pair}-{arm}", pair=pair, arm=arm, point="recovery-memory",
                                      cap=CAP, strata=dict(case=case.name, noise=size),
                                      material=dict(asdict(case), scale=size)), "fresh"))
    jobs = []
    for i, (fixture, panel) in enumerate(fixtures):
        contracts = CONTRACTS if i % 2 == 0 else CONTRACTS[::-1]
        for contract in contracts:
            # Keep the original pair ID because it is also the bound operation.
            job = dict(fixture, key=f"{fixture['key']}-{contract}", match=fixture["key"], contract=contract,
                       strata=dict(fixture["strata"], panel=panel))
            jobs.append(job)
    return jobs
