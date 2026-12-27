"""在完整克隆或源码 ZIP 中核对 Markdown 的本地链接和标题锚点。"""

from collections import Counter
from functools import lru_cache
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
LINK = re.compile(r"\]\(([^)\n]+)\)")
IGNORED = {"venv", "node_modules", "__pycache__"}


def documents(folder):
    # 不遍历运行时数据、第三方包和用户自己的材料。
    for path in sorted(folder.iterdir()):
        if path.is_symlink() or path.name.startswith(".") or path.name in IGNORED:
            continue
        if path.is_dir():
            if path == ROOT / "eval-runs" / "local" or path.name in ("sessions", "bank"):
                continue
            yield from documents(path)
        elif path.suffix == ".md":
            yield path


@lru_cache(maxsize=None)
def anchors(path):
    headings = Counter()
    result = set()
    for title in re.findall(r"^#{1,6}\s+(.+)$", path.read_text(encoding="utf-8-sig"), flags=re.MULTILINE):
        slug = re.sub(r"[^\w\- ]", "", title.lower().strip()).replace(" ", "-")
        result.add(f"{slug}-{headings[slug]}" if headings[slug] else slug)
        headings[slug] += 1
    return result


def check(path, link):
    target = urlsplit(link)
    if target.scheme or target.netloc:
        return
    dest = (path.parent / unquote(target.path)).resolve()
    if not dest.is_relative_to(ROOT) or not dest.exists():
        raise ValueError("路径不存在或超出仓库")
    if target.fragment and dest.suffix == ".md" and unquote(target.fragment) not in anchors(dest):
        raise ValueError("标题锚点不存在")


def main():
    files = list(documents(ROOT))
    issues = []
    count = 0
    for path in files:
        fence = None
        for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            marker = line.lstrip()[:3]
            if marker in ("```", "~~~"):
                if not fence:
                    fence = marker
                elif fence == marker:
                    fence = None
                continue
            if fence:
                continue
            for link in LINK.findall(line):
                if urlsplit(link).scheme:
                    continue
                count += 1
                try:
                    check(path, link)
                except ValueError as error:
                    issues.append(f"{path.relative_to(ROOT)}:{number} {link}  {error}")
        if fence:
            issues.append(f"{path.relative_to(ROOT)}  代码块未闭合")
    if issues:
        raise SystemExit("\n".join(issues))
    print(f"{len(files)} 份 Markdown，已核对 {count} 条本地链接。")


if __name__ == "__main__":
    main()
