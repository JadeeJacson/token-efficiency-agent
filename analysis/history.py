"""校验或恢复早期批次。只读固定 Git 快照或用户指定的 ZIP，不联网、不执行包中脚本。"""

import argparse
import csv
import hashlib
import io
from pathlib import Path, PurePosixPath
import re
import subprocess
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parents[1]
HISTORY = ROOT / "eval-runs" / "history"
RESTORE = ROOT / "eval-runs" / "local" / "restored"
REVISION = "04ba6c11cd0b3e7bba220938092c1565d69e4cdc"


def catalog():
    with (HISTORY / "index.csv").open(encoding="utf-8", newline="") as stream:
        batches = {}
        for row in csv.DictReader(stream):
            name = row["batch"]
            if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", name) or name in batches:
                raise ValueError(f"历史批次名异常 {name!r}")
            batches[name] = row
        return batches


def open_source(row, bundle):
    if bundle:
        return ZipFile(bundle)
    if row["location"] == "early.zip":
        return ZipFile(HISTORY / "early.zip")
    try:
        # 读取特定树，避免切换分支或把旧文件重新写回正式结果目录。
        data = subprocess.check_output(
            ["git", "archive", "--format=zip", REVISION, "--", f"eval-runs/{row['batch']}"],
            cwd=ROOT,
            stderr=subprocess.PIPE,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError(f"需要 Git 提交 {REVISION} 或使用 --bundle 指定完整离线包") from exc
    return ZipFile(io.BytesIO(data))


def read_batch(archive, row):
    """逐文件核对相对路径、字节数、摘要。完整通过前不落盘。"""
    prefix = f"eval-runs/{row['batch']}/"
    records = {}
    remaining = int(row["bytes"])
    for entry in archive.infolist():
        if not entry.filename.startswith(prefix) or entry.is_dir():
            continue
        name = entry.filename[len(prefix) :]
        relative = PurePosixPath(name)
        if (
            not relative.parts
            or relative.is_absolute()
            or ".." in relative.parts
            or str(relative) != name
            or "\\" in name
            or ":" in name
            or name in records
            or entry.file_size > remaining
        ):
            raise ValueError(f"归档路径或大小异常 {name!r}")
        records[name] = archive.read(entry)
        remaining -= len(records[name])
    digest = hashlib.sha256()
    for name, data in sorted(records.items()):
        # 目录摘要与 ZIP 压缩方式、时间戳、平台换行设置无关，正文按原始字节计算。
        digest.update(name.encode() + b"\0" + hashlib.sha256(data).digest())
    if len(records) != int(row["files"]) or remaining or digest.hexdigest() != row["sha256"]:
        raise ValueError(f"原始结果与索引不符 {row['batch']}")
    return records


def restore(folder, records):
    folder.mkdir(parents=True, exist_ok=False)
    for name, data in records.items():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, help="完整历史 ZIP 的本地路径")
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--all", action="store_true", help="校验全部批次，默认仅校验随仓库提供的批次")
    options.add_argument("--restore", metavar="BATCH", help="恢复单个批次到 eval-runs/local/restored/")
    args = parser.parse_args()
    batches = catalog()
    if args.restore and args.restore not in batches:
        parser.error("请从 eval-runs/history/index.csv 选择批次名")
    names = (
        [args.restore]
        if args.restore
        else [name for name, row in batches.items() if args.all or row["location"] == "early.zip"]
    )
    count = 0
    try:
        for name in names:
            row = batches[name]
            with open_source(row, args.bundle) as archive:
                records = read_batch(archive, row)
            if args.restore:
                restore(RESTORE / name, records)
                print(RESTORE / name)
            count += len(records)
    except (ValueError, OSError, BadZipFile) as exc:
        parser.error(str(exc))
    print(f"已核对 {len(names)} 个批次，共 {count:,} 个文件。")


if __name__ == "__main__":
    main()
