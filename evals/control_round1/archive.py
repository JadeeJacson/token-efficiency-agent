"""从私有材料库读取四段锁定指纹的公开历史。"""

import hashlib
import json
from .refine import Revision

# For each source, the same three dialogues recur at all three sizes.
SOURCES = ("2a58119545899b72e8cf", "fe815813adb55a43f1e2", "14d8250e30e528e90326", "6666a665e87a228105cf")


def records(path, source):
    data = (path / "public" / "history" / (source + ".jsonl")).read_bytes().replace(b"\r\n", b"\n")
    if not hashlib.sha256(data).hexdigest().startswith(source):
        raise ValueError("V2 公开材料指纹不一致")
    items = []
    for line in data.splitlines():
        item = json.loads(line)
        key, context = item["id"], item["context"]
        turns = context["dialogue"]
        if isinstance(turns, str):
            turns = turns.split("|EOM|")
        part = [f"{key} / 0 {context['problem']}"] if "problem" in context else []
        for index, turn in enumerate(turns, 1):
            part.append(f"{key} / {index} " + " ".join(turn.splitlines()).strip())
        items.append((key, part, " ".join(turns[1].splitlines()).strip()))
    return items


def select(items, count):
    anchors = [len(items) * current_count // 10 for current_count in (1, 5, 9)]
    rest = sorted(
        set(range(len(items))) - set(anchors),
        key=lambda index: hashlib.sha256(items[index][0].encode()).digest(),
    )
    indices = sorted(anchors + rest[: count - 3])
    blocks, lines, size = [], [], 0
    for index in indices:
        for line in items[index][1]:
            if size + len(line) > 4800 and lines:
                blocks.append("\n".join(lines))
                lines, size = [], 0
            lines.append(line)
            size += len(line) + 1
    blocks.append("\n".join(lines))
    archive = "\n\n".join(blocks)
    answer = {items[anchor][0]: items[anchor][2] for anchor in anchors}
    return archive, answer


# Counts measured on the normalized archive text using cl100k_base ordinary text.
SIZES = (
    ((15, 8039), (48, 32689), (140, 100504)),
    ((12, 8153), (51, 32761), (152, 100010)),
    ((10, 8657), (35, 32895), (103, 100863)),
    ((11, 8195), (45, 32328), (140, 100442)),
)


def history_bank(path):
    if not path:
        raise SystemExit("history 需要 --bank 指向原 TEA-V2/bank")
    bank = {}
    for index, src in enumerate(SOURCES):
        items = records(path, src)
        for level, (count, tokens) in enumerate(SIZES[index]):
            archive, answer = select(items, count)
            evidence = tuple(f"{key} / 2 {text}" for key, text in answer.items())
            actions = []
            for target in evidence:
                offset = archive.splitlines().index(target) + 1
                actions.append(("read", dict(path="archive.txt", offset=offset, limit=1)))
            prompt = (
                "复核独立课次或讨论记录，原始档案在 archive.txt。每行格式为编号 / 序号 空格 正文。"
                "为下面列出的每个编号逐字摘录序号 2 的正文，保留说话者、标点、大小写，去掉编号和序号。"
                "只读，可按需回查。编号为 " + "、".join(answer)
            )
            key = f"H{index + 1}-{(8, 32, 100)[level]}k"
            bank[key] = (
                {"archive.txt": archive},
                [
                    Revision(
                        prompt,
                        {},
                        actions,
                        json.dumps(answer, ensure_ascii=False),
                        evidence,
                        readonly=True,
                        keys=tuple(answer),
                        scene="archive",
                        proxy_tokens=tokens,
                    )
                ],
            )
    return bank
