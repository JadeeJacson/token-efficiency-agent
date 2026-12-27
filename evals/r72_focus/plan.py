"""Four historical materials and eight fresh controlled materials."""

from copy import deepcopy

from evals.r62_r72_refine.memory import materials

ARMS = ("latest-schema-v2", "all-valid", "latest-schema-v3")
GROUPS = ("all", "regression", "fresh")
# Source: verified r62-r72.2 holdout used by the 2026-12-19 repeat panel.
HISTORICAL_NONCE = "ab9b95df313586be64d8133b7b58d5be"
FRESH_NONCE = "r72-focus-fresh-20261219.1"

REGRESSION = (
    ("R72-06", "library", "conditional-asset"),
    ("R72-10", "food", "combined"),
    ("R72-02", "museum", "paraphrase"),
    ("R72-12", "film", "exact-absent"),
)
FRESH = (
    ("R72-06", "archive", "conditional-asset"),
    ("R72-06", "garden", "conditional-default"),
    ("R72-10", "education", "combined"),
    ("R72-02", "repair", "paraphrase"),
    ("R72-12", "sports", "exact-absent"),
    ("R72-05", "studio", "override"),
    ("R72-11", "sports", "authorized-archive"),
)


def cases(group):
    if group not in GROUPS:
        raise ValueError(f"unknown group: {group}")
    if group in ("all", "regression"):
        historical = {
            (current_material["case"], current_material["domain"]): current_material
            for current_material in materials("holdout", HISTORICAL_NONCE)
        }
        for case, domain, mechanism in REGRESSION:
            yield "regression", mechanism, historical[case, domain]
    if group in ("all", "fresh"):
        fresh = {
            (current_material["case"], current_material["domain"]): current_material
            for current_material in materials("retest", FRESH_NONCE)
        }
        for case, domain, mechanism in FRESH:
            material = fresh[case, domain]
            yield "fresh", mechanism, material
            if mechanism == "exact-absent":
                # Same user query, one authoritative record added in place of a distractor.
                present = deepcopy(material)
                record = present["records"][-1]
                assert record[1].startswith("aux") and record[4]
                key = present["catalog"]["missing_key"]
                record[1] = key
                record[5] = "附加设置"
                present.update(variant="present", expected=record[3], required={key: record[3]})
                yield "fresh", "exact-present", present


def plan(group):
    jobs = []
    for panel, mechanism, material in cases(group):
        material_id = f"{panel}-{material['case']}-{material['domain']}-{mechanism}"
        for repeat in (1, 2, 3):
            pair = f"{material_id}-rep{repeat}"
            offset = (int(material["case"][-2:]) + material["seed"] + repeat) % len(ARMS)
            for arm in (*ARMS[offset:], *ARMS[:offset]):
                jobs.append(
                    dict(
                        key=f"{pair}-{arm}",
                        pair=pair,
                        material_id=material_id,
                        arm=arm,
                        cap=6,
                        point="R7.2",
                        material=material,
                        strata=dict(
                            panel=panel,
                            mechanism=mechanism,
                            case=material["case"],
                            domain=material["domain"],
                            category=material["category"],
                            noise=material["noise"],
                            repeat=repeat,
                            variant=material["variant"],
                        ),
                    )
                )
    return jobs
