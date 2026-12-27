"""整理一批评测产物，保留原文件与相对路径，不执行 Git 操作。"""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .provenance import ROOT, analysis_columns, fingerprint, flat_versions, path_step, trial_columns

ARCHIVE = ROOT / "eval-runs" / "archive"
SECRET = re.compile(r"""(?ix)
    \bsk-[\w-]{16,} | \bgh[pousr]_[\w]{20,} | \bgithub_pat_[\w]{20,}
    | \bbearer\s+[a-z0-9._~-]{8,}
    | \b(?:api[_-]?key|authorization|access_token|password)["']?\s*[:=]\s*["']?[^"'\s,}]{4,}
    | -----BEGIN\ [A-Z ]*PRIVATE\ KEY-----
""")
PART = re.compile(r"[\w.-]{1,160}")


def safe(root, key):
    path = root
    for segment in key.split("/"):
        if not PART.fullmatch(segment) or segment.startswith(".") or segment.endswith("."):
            raise ValueError("非法归档路径 " + key)
        path = path / segment
        if path.is_symlink() or path.resolve() != path:
            raise ValueError("拒绝链接或重定向 " + key)
    return path


def write_table(path, rows):
    cols = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=cols)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    key: "'" + value
                    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@"))
                    else value
                    for key, value in row.items()
                }
            )


def collect(root, stage):
    index, steps = [], []

    def copy(key):
        source = safe(root, key)
        data = source.read_bytes()
        text = data.decode("utf-8-sig")
        if SECRET.search(text):
            raise ValueError("疑似凭据，请先人工脱敏 " + key)
        target = safe(stage, key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return text

    def record(cfg, row, prefix, arm, raw, complete):
        ident = dict(arm=arm, id=row["id"], trial=row["trial"])
        trial = row.get("agent") or row
        info = dict(
            **ident,
            raw=raw,
            complete=complete,
            group=row.get("group"),
            status=trial.get("status")
            or ("error" if row.get("error") else "pass" if row["passed"] else "fail"),
            passed=row["passed"],
            stop=trial.get("stop"),
            ms=row.get("ms"),
            turns=trial.get("turns"),
            tools=trial.get("tools"),
        )
        info.update(flat_versions(cfg))
        info.update(trial_columns(trial, prefix))
        info.update(analysis_columns(trial, cfg))
        info.update({"tokens_" + field: value for field, value in trial.get("tokens", {}).items()})
        info.update({"option_" + field: value for field, value in cfg.get("options", {}).items()})
        if "jobs" in cfg:
            info.update(suite_sha=cfg["suite"], max_tokens=cfg["maximum"])
            for position, call in enumerate(row.get("calls", [])):
                steps.append(
                    dict(
                        **ident,
                        file=raw,
                        location=f"/calls/{position}",
                        event="call",
                        name=call["role"],
                        ms=call.get("ms"),
                        request_sha=call.get("request_sha"),
                    )
                )
            if not row.get("agent"):
                info["execution_path"] = " → ".join(tool_call["role"] for tool_call in row.get("calls", []))
                index.append(info)
                return
        for kind, sub, suffix in (("trace", "traces", ".jsonl"), ("outcome", "outcomes", ".json")):
            name = trial[kind]
            if not re.fullmatch(sub + r"/[\w.-]+" + re.escape(suffix), name):
                raise ValueError("无效产物引用 " + name)
        json.loads(copy(info["outcome"]))
        actions = []
        stage_index = None
        for position, line in enumerate(copy(info["trace"]).splitlines(), 1):
            event = json.loads(line)
            kind = event.get("event")
            if not kind:
                continue
            if kind == "stage":
                stage_index = event.get("index")
            steps.append(
                dict(
                    **ident,
                    stage_index=stage_index,
                    file=info["trace"],
                    location=f"L{position}",
                    event=kind,
                    **{
                        field: event.get(field)
                        for field in (
                            "turn",
                            "name",
                            "status",
                            "decision",
                            "ms",
                            "chars",
                            "attempts",
                            "context_cut",
                        )
                    },
                )
            )
            step = path_step(event)
            if step:
                actions.append(step)
        info["execution_path"] = " → ".join(actions)
        index.append(info)

    manifest = json.loads(copy("manifest.json")) if (root / "manifest.json").exists() else {}
    tasks = json.loads(copy("tasks.json")) if (root / "tasks.json").exists() else None
    if manifest and tasks is None:
        raise ValueError("缺少任务快照")
    if "jobs" in manifest:
        if fingerprint(tasks) != manifest["suite"]:
            raise ValueError("任务快照变化")
        paths = [(uid, "results/" + uid + ".json") for uid in manifest["jobs"]]
        complete = all(safe(root, path).is_file() for _, path in paths)
        for uid, path in paths:
            if not safe(root, path).is_file():
                continue
            row = json.loads(copy(path))
            if row["uid"] != uid or any(
                row[field] != manifest["jobs"][uid][field] for field in ("arm", "id", "trial")
            ):
                raise ValueError("模型任务与结果不匹配 " + uid)
            record(manifest, row, "agent/" + uid + "/", row["arm"], path, complete)
    else:
        reports = (
            [root / "report.json"] if (root / "report.json").is_file() else sorted(root.glob("*/report.json"))
        )
        for path in reports:
            key = path.relative_to(root).as_posix()
            report = json.loads(copy(key))
            arm = "" if path.parent == root else path.parent.name
            cfg = report["config"]
            if manifest:
                expected = dict(manifest["config"], options=manifest["arms"][arm]) if arm else manifest
                if cfg != expected:
                    raise ValueError("报告与配置快照不符 " + key)
            if tasks is not None:
                sha = (
                    fingerprint(tasks)
                    if arm
                    else hashlib.sha256(json.dumps(tasks, sort_keys=True).encode()).hexdigest()
                )
                if cfg["suite_sha"] != sha:
                    raise ValueError("任务快照变化 " + key)
            for row in report["trials"]:
                record(report["config"], row, arm + "/" if arm else "", arm, key, report["complete"])
    if not index:
        raise ValueError("未发现已执行的评测，请选择单次运行的根目录")
    for key in ("trials.csv", "effects.csv", "decisions.csv", "summary.json", "batch-vs-live.json"):
        if (root / key).is_file():
            copy(key)
    write_table(stage / "index.csv", index)
    write_table(stage / "steps.csv", steps)


def hashes(folder):
    result = {}
    for file in sorted(folder.rglob("*")):
        key = file.relative_to(folder).as_posix()
        if safe(folder, key).is_file() and key != "sha256.json":
            result[key] = hashlib.sha256(file.read_bytes()).hexdigest()
    return result


def verify(folder):
    folder = folder.resolve()
    expected = json.loads(safe(folder, "sha256.json").read_text(encoding="utf-8"))
    if not expected or hashes(folder) != expected:
        raise ValueError("归档文件与校验清单不一致")


def archive(source, name, parent=ARCHIVE):
    parent = parent.resolve()
    if "/" in name or not name:
        raise ValueError("请输入单个归档名")
    dest = safe(parent, name)
    if dest.exists():
        raise FileExistsError(dest)
    parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=parent) as tmp:
        stage = Path(tmp).resolve() / "data"
        stage.mkdir()
        collect(source.resolve(), stage)
        (stage / "sha256.json").write_text(json.dumps(hashes(stage), indent=2), encoding="utf-8")
        verify(stage)
        stage.rename(dest)
    return dest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--name")
    mode.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    try:
        if args.verify:
            verify(args.source)
            print("文件校验通过")
        else:
            print("已整理，请人工检查后再提交", archive(args.source, args.name))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
