"""Deterministic blocked assignments. Trial order never enters the prompt."""

from hashlib import sha256
from collections import Counter
import json

from . import VERSION


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(dump(value).encode()).hexdigest()


ARMS = {
    "R": ["write", "choice", "choice+board"],
    "C": ["full", "threshold", "reserve", "mask", "summary"],
    "E": ["write", "edit", "choice"],
    "F": ["serial", "batch", "flow"],
    "P": ["direct", "prompt", "board"],
    "D": ["solo", "reader", "cited"],
    "H": ["local", "always", "exception"],
    "L": ["all", "current", "scoped"],
}
# The same four assignments always represent 00, 10, 01, 11.
CROSS = {
    "R": ["write", "choice", "write+board", "choice+board"],
    "C": ["full", "reserve", "full+notes", "reserve+notes"],
    "E": ["write", "choice", "write+stop", "choice+stop"],
    "F": ["batch", "flow", "batch+board", "flow+board"],
    "D": ["solo", "cited", "solo+board", "cited+board"],
}
# Fixed challengers. Selection never depends on observing the validation set.
PAIRS = {
    "R": ["write", "choice"],
    "C": ["full", "reserve"],
    "E": ["write", "choice"],
    "F": ["batch", "flow"],
    "P": ["direct", "board"],
    "D": ["solo", "cited"],
    "H": ["local", "exception"],
    "L": ["all", "scoped"],
}
CAP = 12
PHASES = ("smoke", "dev", "scale", "cross", "repeat", "holdout", "stress", "shell")
SIZES = {
    "smoke": "s",
    "dev": "m",
    "scale": "sml",
    "cross": "ml",
    "repeat": "m",
    "holdout": "ml",
    "stress": "x",
    "shell": "sml",
}


def plan(phases, groups):
    jobs = []
    for phase in phases:
        arms = {
            "shell": {"E": ["terminal", "choice", "mixed"]},
            "cross": CROSS,
            "repeat": PAIRS,
            "holdout": PAIRS,
            "stress": PAIRS,
        }.get(phase, ARMS)
        for group, choices in arms.items():
            if group not in groups:
                continue
            if phase == "stress" and group not in "CFDL":
                continue
            # full Latin rotations; smoke is only a connectivity check
            count = 1 if phase == "smoke" else 4 if phase == "holdout" else len(choices)
            for rep in range(3 if phase == "repeat" else 1):
                blocks = []
                for case_number in [2] if phase == "smoke" else range(1, 7):
                    for size in SIZES[phase]:
                        for seed in range(count):
                            pair = f"{phase}-{group}{case_number}-{size}-{seed}-{rep}"
                            pos = (case_number + seed + rep + "smlx".index(size)) % len(choices)
                            order = choices[pos:] + choices[:pos]
                            variants = (
                                ["keep", "change"] if group == "P" and case_number >= 4 else ["standard"]
                            )
                            for variant in variants:
                                label = pair if variant == "standard" else pair + "-" + variant
                                blocks.append(
                                    [
                                        dict(
                                            key=label + "-" + arm,
                                            pair=label,
                                            phase=phase,
                                            group=group,
                                            n=case_number,
                                            size=size,
                                            seed=seed,
                                            variant=variant,
                                            rep=rep,
                                            arm=arm,
                                            position=index,
                                        )
                                        for index, arm in enumerate(order)
                                    ]
                                )
                for block in sorted(blocks, key=lambda current_block: digest(current_block[0]["pair"])):
                    jobs.extend(block)
    return jobs


def describe(jobs):
    counts = Counter(f"{job['phase']}/{job['group']}" for job in jobs)
    return dict(
        version=VERSION,
        trials=len(jobs),
        blocks=len({job["pair"] for job in jobs}),
        calls_max=len(jobs) * CAP,
        by_panel=dict(counts),
        sha=digest(jobs),
    )
