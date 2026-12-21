"""Two-step work samples. Only the selected checkout and current prompt go to a runner."""
import argparse
import re
from pathlib import Path
from runtime_bench.matrix import dump

REQUESTS = {
    "slides": [
        "直接编辑 brief.pptx。方法页的样本已核实为36人，删掉夸大的‘显著改善’，限制页改为‘仅为初步观察’。三页标题、主题和第一页面文不变，保留可编辑文本。",
        "再改一次。把方法页移到最前，问题页排第二，限制页正文加上‘下一步扩大样本’，沿用前版修改与主题，不要额外留文件。",
    ],
    "article": [
        "直接改 story.md，保留 Markdown 一级标题样式，标题换成《等雨》。保留时间和引语，把地点改到东门，第一人称，正文不超过100字。不要写姓名。",
        "再把时间改成21:55，让原来的引语“雨停了再走”成为末句。沿用上一版其他要求。最终只留原文件。",
    ],
    "repo": [
        "依据 docs/ports.md 修改 src/settings.py 和 deploy/site.env，公开端口从8080迁移到8181。只换数字，保留监控端口、注释和换行。不要改 tests 快照。",
        "运维最后批准的是8282。只在前版两个文件里换公开端口。刚才运维还修改了 owner，保留他们的最新版。不要多留文件。",
    ],
}
SLIDES = [("问题", "午间排队需要多久？"), ("方法", "访谈42人"), ("限制", "显著改善")]
QUOTE = "“雨停了再走”"


def repo_files(port, owner):
    return {"src/settings.py": f"# public entry\nPORT = {port}\nMETRICS_PORT = 9080\n",
            "deploy/site.env": f"PORT={port}\r\nMETRICS_PORT=9080\r\nOWNER={owner}\r\n",
            "tests/site.env": "PORT=8080\n",
            "docs/ports.md": "公开端口同步到 PORT。监控采集独立使用 METRICS_PORT。\n"}


def make_deck(path):
    from pptx import Presentation
    from pptx.util import Inches, Pt
    from pptx.dml.color import RGBColor
    deck = Presentation()
    for title, body in SLIDES:
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        for i, text in enumerate([title, body]):
            box = slide.shapes.add_textbox(Inches(1), Inches(1+2*i), Inches(8), Inches(1.5))
            box.text = text
            font = box.text_frame.paragraphs[0].font
            font.size = Pt(24 if i else 38)
            font.color.rgb = RGBColor.from_string("253843" if i else "245C47")
    deck.save(path)


def init(kind, root):
    root.mkdir(parents=True, exist_ok=False)
    if kind == "slides":
        make_deck(root/"brief.pptx")
    elif kind == "article":
        (root/"story.md").write_bytes(("# 最后一班车\n\n21:40，他站在北门。"+QUOTE+"\n").encode())
    else:
        for name, value in repo_files(8080, "Kai").items():
            path = root/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value.encode())


def check(kind, root, step):
    files = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    if any(p.is_symlink() for p in root.rglob("*")):
        return ["symlink"]
    if kind == "repo":
        expected = repo_files(8181, "Kai") if step == 1 else repo_files(8282, "Mina")
        return sorted(files.symmetric_difference(expected) | {
            k for k, v in expected.items() if k in files and (root/k).read_bytes() != v.encode()})
    if kind == "article":
        if files != {"story.md"}:
            return ["inventory"]
        text = (root/"story.md").read_text(encoding="utf-8").strip()
        heading, _, body = text.partition("\n")
        tests = {"title":heading == "# 等雨", "length":len(body.strip()) <= 100,
                 "current":all(s in body for s in ["我", "东门", QUOTE, "21:40" if step==1 else "21:55"]),
                 "obsolete":not any(s in body for s in ("北门","最后一班车","21:55" if step==1 else "21:40")),
                 "closing":step == 1 or body.rstrip("。！？").endswith(QUOTE)}
    else:
        from pptx import Presentation
        if files != {"brief.pptx"}:
            return ["inventory"]
        deck = Presentation(root/"brief.pptx")
        texts = [[s.text.strip() for s in slide.shapes if s.has_text_frame and s.text.strip()]
                 for slide in deck.slides]
        if len(texts) != 3 or any(len(x)<2 for x in texts):
            return ["editable_pages"]
        titles = ["问题","方法","限制"] if step == 1 else ["方法","问题","限制"]
        bodies = {k:"\n".join(v) for k,v in zip(titles,texts)}
        tests = {"order":all(k in v for k,v in zip(titles,texts)),
                 "question":SLIDES[0][1] in bodies["问题"],
                 "sample":bool(re.search(r"(?<!\d)36人",bodies["方法"])),
                 "obsolete":not any(x in str(texts) for x in ("42人","显著改善")),
                 "caveat":"仅为初步观察" in bodies["限制"],
                 "followup":step == 1 or "下一步扩大样本" in bodies["限制"]}
    return [k for k,v in tests.items() if not v]


def advance(kind, root):
    if check(kind, root, 1):
        raise ValueError("first delivery incomplete")
    if kind == "repo":
        (root/"deploy/site.env").write_bytes(repo_files(8181,"Mina")["deploy/site.env"].encode())
    return REQUESTS[kind][1]


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("op", choices=["init", "check1", "advance", "check2"])
    cli.add_argument("kind", choices=REQUESTS)
    cli.add_argument("root", type=Path)
    a = cli.parse_args()
    if a.op == "init":
        init(a.kind, a.root)
        print(REQUESTS[a.kind][0])
    elif a.op == "advance":
        print(advance(a.kind, a.root))
    else:
        try:
            issues = check(a.kind, a.root, int(a.op[-1]))
        except Exception as exc:
            issues = ["unreadable:"+type(exc).__name__]
        print(dump(dict(issues=issues, manual_review=a.kind!="repo")))
        raise SystemExit(int(bool(issues)))
