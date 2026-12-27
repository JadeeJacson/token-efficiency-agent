"""Regenerate the checked-in design index with python -m evals.r5b.catalog."""

import csv
from pathlib import Path

from .suite import ARMS, plan


def save(path):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow("task_id stage case seed cohort arms prior prompt".split())
        for stage, arms in ARMS.items():
            jobs, tasks = plan(stage, "all")
            for tid, task in tasks.items():
                job = next(trial_job for trial_job in jobs if trial_job["task_id"] == tid)
                writer.writerow(
                    [
                        tid,
                        stage,
                        job["case"],
                        job["seed"],
                        job["cohort"],
                        " ".join(arms),
                        task["prior"],
                        task["prompt"],
                    ]
                )


if __name__ == "__main__":
    save(Path(__file__).with_suffix(".csv"))
