"""Optional serial queue. Never schedules holdout. Requires --live to contact a model."""

import argparse
from pathlib import Path
import sys
import zipfile

from .__main__ import main, parser
from .suite import ARMS


def run(argv=None):
    arg_parser = argparse.ArgumentParser(description=__doc__)
    mode = arg_parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--live", action="store_true")
    arg_parser.add_argument("--out", type=Path, required=True)
    arg_parser.add_argument("--config", type=Path, default=Path("config.toml"))
    arg_parser.add_argument("--window", type=int)
    arg_parser.add_argument("--profile", default="flash38")
    arg_parser.add_argument("--part", choices=("first", "rest", "all"), default="all")
    arg_parser.add_argument("--resume", action="store_true")
    args = arg_parser.parse_args(argv)
    if args.live and not args.window:
        arg_parser.error("--live 需要实际 --window")
    if args.resume and not (args.offline or args.live):
        arg_parser.error("续跑必须选择原模式")
    root = args.out
    if args.live or args.offline:
        if args.resume and not root.is_dir():
            arg_parser.error("--resume 需要原目录")
        root.mkdir(parents=True, exist_ok=args.resume)
    folders = []
    for stage in ARMS:
        if stage == "holdout":
            continue
        folder = root / stage
        cmd = [stage, "--part", args.part, "--out", str(folder)]
        if args.live:
            cmd.extend(
                [
                    "--live",
                    "--config",
                    str(args.config),
                    "--profile",
                    args.profile,
                    "--window",
                    str(args.window),
                ]
            )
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
        tmp = root / "review.tmp"
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for folder in folders:
                archive.write(folder / "review.zip", folder.name + "/review.zip")
        tmp.replace(root / "dev-review.zip")
        print(root / "dev-review.zip")
    return 0


if __name__ == "__main__":
    sys.exit(run())
