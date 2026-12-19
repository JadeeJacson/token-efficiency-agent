"""Deterministic blocked assignments. Trial order never enters the prompt."""
from hashlib import sha256
from collections import Counter
import json

from . import VERSION


def dump(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(x):
    return sha256(dump(x).encode()).hexdigest()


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
PAIRS = {"R":["write","choice"],"C":["full","reserve"], "E":["write","choice"], "F":["batch","flow"],
         "P":["direct","board"], "D":["solo","cited"], "H":["local","exception"],
         "L":["all","scoped"]}
CAP = 12
PHASES = ("smoke", "dev", "scale", "cross", "repeat", "holdout", "stress", "shell")
SIZES = {"smoke":"s", "dev":"m", "scale":"sml", "cross":"ml", "repeat":"m",
         "holdout":"ml", "stress":"x", "shell":"sml"}


def plan(phases, groups):
    jobs = []
    for phase in phases:
        arms = {"shell":{"E":["terminal","choice","mixed"]}, "cross":CROSS,
                "repeat":PAIRS, "holdout":PAIRS, "stress":PAIRS}.get(phase, ARMS)
        for g, choices in arms.items():
            if g not in groups:
                continue
            if phase == "stress" and g not in "CFDL":
                continue
            # full Latin rotations; smoke is only a connectivity check
            count = 1 if phase == "smoke" else 4 if phase == "holdout" else len(choices)
            for rep in range(3 if phase == "repeat" else 1):
                blocks = []
                for n in ([2] if phase == "smoke" else range(1,7)):
                    for size in SIZES[phase]:
                        for seed in range(count):
                            pair = f"{phase}-{g}{n}-{size}-{seed}-{rep}"
                            pos = (n + seed + rep + "smlx".index(size)) % len(choices)
                            order = choices[pos:] + choices[:pos]
                            variants = ["keep","change"] if g=="P" and n>=4 else ["standard"]
                            for variant in variants:
                                label = pair if variant=="standard" else pair+"-"+variant
                                blocks.append([dict(key=label+"-"+arm, pair=label, phase=phase,
                                                    group=g, n=n, size=size, seed=seed, variant=variant,
                                                    rep=rep, arm=arm, position=i)
                                               for i,arm in enumerate(order)])
                for block in sorted(blocks, key=lambda b:digest(b[0]["pair"])):
                    jobs.extend(block)
    return jobs


def describe(jobs):
    counts = Counter(f"{j['phase']}/{j['group']}" for j in jobs)
    return dict(version=VERSION, trials=len(jobs), blocks=len({j["pair"] for j in jobs}),
                calls_max=len(jobs)*CAP, by_panel=dict(counts), sha=digest(jobs))
