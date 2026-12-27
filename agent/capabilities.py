"""交互宿主和隔离评测共用的文件操作与项目记忆。"""

import hashlib
import json
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile

from .tools import Tool


def replace_unique(text, old, new):
    if (
        not isinstance(old, str)
        or not isinstance(new, str)
        or not old
        or text.find(old) < 0
        or text.find(old) != text.rfind(old)
    ):
        raise ValueError("旧内容需要唯一匹配")
    return text.replace(old, new, 1)


def atomic_write(path, data, original=None):
    tmp = NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(tmp.name)
    try:
        with tmp:
            tmp.write(data)
        if original is not None:
            if path.read_bytes() != original:
                raise ValueError("文件已变化，请重新读取")
            temp.chmod(stat.S_IMODE(path.stat().st_mode))
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def workspace_file(root, name):
    if not isinstance(name, str) or not name:
        raise ValueError("需要文件名")
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError("只允许工作区内已有文件")
    if path.stat().st_size > 2_000_000:
        raise ValueError("文件超过 2 MB")
    return path


class EditTool(Tool):
    name = "edit"
    description = "用 new 替换工作区 UTF-8 文件中唯一一段 old。先 read，必要时增加匹配上下文。"
    params = {
        "type": "object",
        "properties": {key: {"type": "string"} for key in ("path", "old", "new")},
        "required": ["path", "old", "new"],
        "additionalProperties": False,
    }

    def run(self, args, ctx):
        try:
            path = workspace_file(ctx.cwd, args.get("path"))
            raw = path.read_bytes()
            text = raw.decode("utf-8")
            old, new = args.get("old"), args.get("new")
            if (
                isinstance(old, str)
                and isinstance(new, str)
                and "\r\n" in text
                and "\n" not in text.replace("\r\n", "")
            ):
                old, new = [value.replace("\r\n", "\n").replace("\n", "\r\n") for value in (old, new)]
            changed = replace_unique(text, old, new)
            atomic_write(path, changed.encode("utf-8"), raw)
        except (OSError, ValueError, RuntimeError) as exc:
            return f"Error: {exc}"
        return "已替换一次 " + args["path"]


class GrepTool(Tool):
    name = "grep"
    description = "在工作区文本文件内按字面量搜索，返回路径、行号和内容。path 可限定单文件。"
    params = {
        "type": "object",
        "properties": {"query": {"type": "string"}, "path": {"type": "string"}},
        "required": ["query"],
        "additionalProperties": False,
    }

    def run(self, args, ctx):
        query = args.get("query")
        if not isinstance(query, str) or not query.strip():
            return "Error: 需要非空 query"
        root = ctx.cwd.resolve()
        try:
            paths = [workspace_file(root, args["path"])] if "path" in args else self.files(root)
            found, size = [], 0
            for index, path in enumerate(paths):
                if index >= 500 or size >= 12_000_000:
                    found.append("… 达到搜索预算")
                    break
                try:
                    size += path.stat().st_size
                    text = path.read_text(encoding="utf-8")
                except (OSError, UnicodeError):
                    continue
                for line_no, line in enumerate(text.splitlines(), 1):
                    if query in line:
                        found.append(f"{path.relative_to(root)}:{line_no}: {line[:400]}")
                        if len(found) >= 50:
                            return ctx.deliver("\n".join(found) + "\n… 已到 50 条上限")
            return ctx.deliver("\n".join(found) or "未匹配")
        except (OSError, ValueError, RuntimeError) as exc:
            return f"Error: {exc}"

    @staticmethod
    def files(root):
        for folder, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = sorted(
                directory
                for directory in dirs
                if not directory.startswith(".")
                and directory not in {"sessions", "eval-runs", "node_modules", "venv", "__pycache__"}
                and (Path(folder) / directory).resolve() == Path(folder) / directory
            )
            for name in sorted(files):
                if name.startswith(".") or name == "config.toml":
                    continue
                try:
                    yield workspace_file(root, str(Path(folder) / name))
                except (OSError, ValueError, RuntimeError):
                    continue


class ProjectMemory:
    """Explicit notes are isolated by workspace and excluded from Git by default."""

    def __init__(self, folder, cwd, enabled=False):
        key = hashlib.sha256(os.path.normcase(str(cwd.resolve())).encode()).hexdigest()
        self.path = folder / "memory" / (key + ".json")
        self.enabled = enabled

    def read(self):
        if not self.path.exists():
            return {}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if (
            not isinstance(data, dict)
            or len(data) > 32
            or not all(
                re.fullmatch(r"[\w.-]{1,48}", key) and isinstance(value, str) and len(value) <= 500
                for key, value in data.items()
            )
        ):
            raise ValueError("记忆格式错误，检查本地记忆文件")
        return data

    def command(self, arg):
        parts = arg.split(maxsplit=2)
        if arg in ("on", "off"):
            self.enabled = arg == "on"
            return "项目记忆已开启，将随请求发送" if self.enabled else "项目记忆已关闭"
        data = self.read()
        if arg in ("", "list"):
            return (
                "项目记忆 · "
                + ("已开启" if self.enabled else "未开启")
                + "\n"
                + "\n".join(f"{field} = {field_value}" for field, field_value in data.items())
            )
        if len(parts) == 3 and parts[0] == "set":
            key, value = parts[1:]
            if (
                not re.fullmatch(r"[\w.-]{1,48}", key)
                or len(value) > 500
                or key not in data
                and len(data) >= 32
            ):
                raise ValueError("键限 48 字符，值限 500 字符，每项目最多 32 条")
            data[key] = value
        elif len(parts) == 2 and parts[0] == "forget" and parts[1] in data:
            del data[parts[1]]
        else:
            raise ValueError("/memory list | on | off | set 键 内容 | forget 已有键")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self.path, json.dumps(data, ensure_ascii=False, indent=2).encode())
        return "记忆已更新" + ("" if self.enabled else " · 仅本地保存，/memory on 启用")
