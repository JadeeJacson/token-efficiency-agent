"""Optional serial queue. Never schedules holdout. Requires --live to contact a model."""
import argparse
from pathlib import Path
import sys
import zipfile

from .__main__ import main, parser
from .suite import ARMS


def run(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--live", action="store_true")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--config", type=Path, default=Path("config.toml"))
    p.add_argument("--window", type=int)
    p.add_argument("--profile", default="flash38")
    p.add_argument("--part", choices=("first", "rest", "all"), default="all")
    p.add_argument("--resume", action="store_true")
    args = p.parse_args(argv)
    if args.live and not args.window:
        p.error("--live 需要实际 --window")
    if args.resume and not (args.offline or args.live):
        p.error("续跑必须选择原模式")
    root = args.out
    if args.live or args.offline:
        if args.resume and not root.is_dir():
            p.error("--resume 需要原目录")
        root.mkdir(parents=True, exist_ok=args.resume)
    folders = []
    for stage in ARMS:
        if stage == "holdout":
            continue
        folder = root/stage
        cmd = [stage, "--part", args.part, "--out", str(folder)]
        if args.live:
            cmd.extend(["--live", "--config", str(args.config), "--profile", args.profile, "--window", str(args.window)])
        if args.offline:
            cmd.append("--offline")
        if args.resume and folder.exists():
            cmd.append("--resume")
        status = main(parser().parse_args(cmd))
        if status:
            print("暂停于", folder, "请核对 report.json、流水和运行状态")
            return status
        folders.append(folder)
    if args.live or args.offline:
        tmp = root/"review.tmp"
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for folder in folders:
                z.write(folder/"review.zip", folder.name+"/review.zip")
        tmp.replace(root/"dev-review.zip")
        print(root/"dev-review.zip")
    return 0


if __name__ == "__main__":
    sys.exit(run())

