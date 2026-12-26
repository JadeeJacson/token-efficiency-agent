"""Stable group sizes, seed domains and within-material arm rotations."""

from . import memory, recovery

SEEDS = {
    "r61": (6111, 6112),
    "r61-confirm": (6121, 6122, 6123),
    "r71-dev": (7111, 7112),
    "r71-holdout": (7121, 7122, 7123),
    "r71-scale": (7131,),
}
FOLLOWUP = {"r61": "r61-confirm", "r71-dev": "r71-holdout", "r71-holdout": "r71-scale"}
FROZEN = frozenset(FOLLOWUP.values())


def plan(group, part="all", freeze=None):
    seeds = SEEDS[group]
    if part != "all" and group not in ("r61", "r71-dev"):
        raise ValueError("first/rest 仅适用于两个开发批次")
    frozen = freeze or {}
    nonce = frozen.get("nonce", "offline")
    candidate = frozen.get("candidate", "latest-schema")
    is_recovery = group.startswith("r61")
    if is_recovery:
        arms = recovery.ARMS if group == "r61" else ("plain", "status-split")
        materials = recovery.materials(group, seeds, nonce)
    else:
        arms = {
            "r71-dev": memory.DEV_ARMS,
            "r71-holdout": ("off", candidate),
            "r71-scale": ("off", candidate, "all_valid"),
        }[group]
        materials = memory.materials(group, seeds, nonce)
    jobs = []
    selected = {"first": seeds[:1], "rest": seeds[1:], "all": seeds}[part]
    for material in materials:
        if material["seed"] not in selected:
            continue
        noise = material.get("noise", 0)
        pair = f"{material['case']}-{material['seed']}-n{noise}"
        rotation = (sum(map(int, material["case"].split("-")[-1])) + material["seed"] + noise) % len(arms)
        for arm in arms[rotation:] + arms[:rotation]:
            jobs.append(
                dict(
                    key=f"{pair}-{arm}",
                    pair=pair,
                    arm=arm,
                    cap=4,
                    point="R6.1" if is_recovery else "R7.1",
                    strata=dict(
                        case=material["case"],
                        domain=material["domain"],
                        category=material["category"],
                        noise=noise,
                    ),
                    material=material,
                )
            )
    return jobs
