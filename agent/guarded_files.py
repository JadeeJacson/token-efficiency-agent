"""Read versions are scoped to one user request. Never infer them from old tool output."""
from copy import deepcopy
from hashlib import sha256
import re

from .capabilities import atomic_write, replace_unique, workspace_file
from .tools import ReadTool
from .metrics import delivery_sizes


def version(raw):
    return sha256(raw).hexdigest()


class VersionRead(ReadTool):
    def __init__(self, owner, excerpt):
        self.owner, self.excerpt = owner, excerpt

    def run(self, args, ctx):
        try:
            name = args.get("path")
            if isinstance(name, str):
                target = (ctx.cwd / name).resolve()
                if target.is_relative_to(ctx.cwd.resolve()) and not target.exists():
                    return "Error: 文件不存在，已明确授权新建时可使用 write"
            path = workspace_file(ctx.cwd, name)
            before = version(path.read_bytes())
            result = super().run(args, ctx)
            if before != version(path.read_bytes()):
                self.owner.versions.pop(path, None)
                return "Error: 读取时文件已变化，请重读"
            if not result.startswith("Error:") and (not path.stat().st_size or
                                                    (ctx.delivery or {}).get("read_data")):
                self.owner.versions[path] = before
                self.owner._meta(event="version", path=args["path"], sha256=before)
            ref = (ctx.delivery or {}).get("ref")
            if ref:
                header = f"[本次 read 选段，fetch {ref}]\n"
                body = self.excerpt(ctx.result_store.refs[ref], self.owner.query, ctx.output_chars - len(header))
                result = header + body
                length = ctx.delivery["original_chars"]
                ctx.delivery.update(delivery_sizes(length, len(body) - 6, len(result)),
                                    mode="lexical_preview", visible_fraction=len(result) / length)
            return result
        except (OSError, ValueError, RuntimeError) as exc:
            return f"Error: {exc}"


def newline(text, style):
    return re.sub(r"\r\n|\r|\n", lambda _: style, text)


def transform(original, args, edit):
    mode = args.get("eol", "preserve")
    if mode not in ("preserve", "lf", "crlf", "exact"):
        raise ValueError("eol 无效")
    styles = set(re.findall(r"\r\n|\r|\n", original))
    style = next(iter(styles)) if len(styles) == 1 else None
    if edit:
        old, new = args["old"], args["new"]
        if style:
            old = newline(old, style)
            if mode == "preserve":
                new = newline(new, style)
        if not old or old not in original:
            raise ValueError("零匹配，请核对原文")
        if original.find(old) != original.rfind(old):
            raise ValueError("多处匹配，请增加上下文")
        text = replace_unique(original, old, new)
    else:
        text = args["content"]
        if mode == "preserve" and len(styles) > 1:
            raise ValueError("混合换行，请用 edit 或明确 eol")
        if style and mode == "preserve":
            text = newline(text, style)
    if mode in ("lf", "crlf"):
        text = newline(text, "\n" if mode == "lf" else "\r\n")
    elif style and mode == "preserve" and text:
        if original.endswith(style) and not text.endswith(style):
            text += style
        elif not original.endswith(style) and text.endswith(style):
            text = text.removesuffix(style)
    return text.encode("utf-8")


class GuardedChange:
    def __init__(self, owner, tool):
        self.owner, self.name = owner, tool.name
        self.description = tool.description + " 已有文件需本轮先 read。明确要求转换时设置 eol。"
        self.params = deepcopy(tool.params)
        self.params["additionalProperties"] = False
        self.params["properties"]["eol"] = {"type": "string", "enum": ["preserve", "lf", "crlf", "exact"]}

    def run(self, args, ctx):
        try:
            if (set(args) - set(self.params["properties"]) or not args.get("path")
                    or any(not isinstance(args.get(k), str) for k in self.params["required"])):
                raise ValueError("缺少必要字符串参数或存在未知字段")
            root = ctx.cwd.resolve()
            path = (root / args["path"]).resolve()
            if not path.is_relative_to(root) or path == root:
                raise ValueError("仅可写工作区文件")
            raw = None
            if path.exists():
                raw = workspace_file(root, args["path"]).read_bytes()
                if self.owner.versions.get(path) != version(raw):
                    raise ValueError("缺少当前版本或文件已变化，请先重新 read")
            elif self.name == "edit" or path in self.owner.versions:
                raise ValueError("原文件不存在，请核实状态")
            data = transform((raw or b"").decode("utf-8"), args, self.name == "edit")
            if raw == data:
                return "无需重复写入，内容一致"
            if raw is None:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as stream:
                    stream.write(data)
            else:
                atomic_write(path, data, raw)
            self.owner.versions[path] = version(data)
            self.owner.changed.add(path)
            self.owner._meta(event="change", path=args["path"], before=version(raw) if raw is not None else None,
                             after=version(data), eol=args.get("eol", "preserve"))
            return "已写入 " + args["path"]
        except (OSError, ValueError, RuntimeError) as exc:
            return f"Error: {exc}"
