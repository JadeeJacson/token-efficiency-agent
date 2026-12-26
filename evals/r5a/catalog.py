"""Read-only catalog and rankers. No access to case IDs, labels or target values."""

import hashlib
import math
import random
import re
from collections import Counter
from functools import lru_cache

from evals.pilot.strategies import bm25, tool
from lab.runtime import rank

# Canonical label, alternate Chinese expressions. Only the label enters schemas.
DOMAINS = {
    "order": "订单 购物单 交易单",
    "ticket": "工单 服务单 支持单",
    "repo": "代码库 仓库 项目代码",
    "event": "日程 会议安排 行事历",
    "log": "运行日志 应用记录 服务日志",
    "file": "文件 文档 磁盘资料",
    "db": "数据库 数据表 关系库",
    "project": "项目 研发计划 工程计划",
}
FIELDS = {
    "owner": "负责人 经办人 谁负责",
    "status": "状态 进展 当前进度",
    "region": "区域 所属地区 所在地",
    "version": "版本 修订号 版次",
    "group": "团队 小组 所属部门",
    "time": "更新时间 最后变更时间 最近更新",
    "quota": "配额 限额 可用额度",
    "priority": "优先级 紧急度 重要程度",
}
SCOPES = {
    "prod": "生产 线上 正式环境",
    "test": "测试 沙盒 联调环境",
    "archive": "归档 历史 旧档",
    "pending": "待发布 预发 暂存",
}
AXES = (DOMAINS, FIELDS, SCOPES)
NAMES = [f"{domain}_{field}_{scope}" for domain in DOMAINS for field in FIELDS for scope in SCOPES]
HOT = "order_owner_prod"
SIZES = (4, 16, 64, 128, 256)
METHODS = ("eager", "core", "keyword", "tfidf", "bm25", "semantic", "hierarchy", "hybrid")


def phrase(name, alt=0):
    domain, field, scope = [axis[key].split()[alt] for key, axis in zip(name.split("_"), AXES)]
    return f"{scope}的{domain}的{field}"


def definition(name):
    return tool(name, "按记录编号 id 查询" + phrase(name) + "，返回 value。", id="string")


def value(salt, name, record):
    return "V" + hashlib.sha256(f"{salt}/{name}/{record}".encode()).hexdigest()[:10].upper()


def pool(seed):
    # Nested libraries. Hot, cold, confusing sibling, different domain, then shuffled distractors.
    rng = random.Random(f"tools/{seed}")
    domain = rng.choice(list(DOMAINS)[1:])
    field = rng.choice(list(FIELDS)[1:])
    base = [HOT, f"{domain}_{field}_prod", f"{domain}_{field}_test", "order_status_archive"]
    other = [name for name in NAMES if name not in base]
    rng.shuffle(other)
    return base + other


@lru_cache(maxsize=4096)
def vector(text):
    # Transparent concept embedding, independent of the question generator.
    text = text.lower()
    tokens = set(re.findall("[a-z]+", text))
    return frozenset(
        key
        for axis in AXES
        for key, field_value in axis.items()
        if key in tokens or any(alias in text for alias in field_value.split())
    )


_encoder = None


def configure(directory):
    """Optional, local-only sentence encoder. A missing model is a hard error."""
    global _encoder
    _encoder = None
    if directory is None:
        return "concept-v1"
    if not directory.is_dir():
        raise ValueError("请提供已有的本地句向量模型目录")
    import sentence_transformers

    dig = hashlib.sha256()
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            dig.update(path.relative_to(directory).as_posix().encode())
            with path.open("rb") as stream:
                dig.update(hashlib.file_digest(stream, "sha256").digest())
    _encoder = sentence_transformers.SentenceTransformer(
        str(directory.resolve()), local_files_only=True, trust_remote_code=False, device="cpu"
    )
    return sentence_transformers.__version__ + "/" + dig.hexdigest()


def semantic(query, docs):
    if _encoder is not None and docs:
        mat = _encoder.encode([query, *docs], normalize_embeddings=True, show_progress_bar=False)
        return [docs[index] for index in (-(mat[1:] @ mat[0])).argsort(kind="stable")]

    query_vector = vector(query)

    def score(document):
        document_vector = vector(document)
        return len(query_vector & document_vector) / math.sqrt(
            max(1, len(query_vector) * len(document_vector))
        )

    return [document for document in sorted(docs, key=score, reverse=True) if score(document)]


def search(names, query, method):
    docs = [name + " " + definition(name).description for name in names]
    if method == "hierarchy":
        # Route to two domains via their aggregate lexical scores.
        groups = [domain + " " + DOMAINS[domain].split()[0] for domain in DOMAINS]
        keys = [item.split()[0] for item in bm25(query.replace("_", " "), groups)[:2]]
        if keys:
            docs = [document for document in docs if document.split("_")[0] in keys]
    if method in ("keyword", "tfidf"):
        hits = rank(query, docs, "keyword" if method == "keyword" else "vector")
    elif method == "semantic":
        hits = semantic(query, docs)
    elif method == "hybrid":
        scores = Counter()
        for listing in (bm25(query, docs), semantic(query, docs)):
            for index, document in enumerate(listing, 1):
                scores[document] += 1 / (60 + index)
        hits = sorted(scores, key=scores.get, reverse=True)
    elif method in ("bm25", "hierarchy", "core"):
        hits = bm25(query, docs)
    else:
        raise ValueError(method)
    return [item.split()[0] for item in hits]


def recall(hits, target):
    pos = hits.index(target) + 1 if target in hits else 0
    return {**{f"recall{key}": int(0 < pos <= key) for key in (1, 3, 5)}, "rr": 1 / pos if pos else 0}
