"""Cross-session synthetic facts, scoped immutable SQLite store and actual request evidence."""

import json
import random
import re
from time import perf_counter

from agent.model import Reply, ToolCall
from agent.session import Session
from evals.provenance import fingerprint
from lab.memory_v3 import HINTS, OVERRIDE, selective, bm25
from r6.effects import transaction
from r6.probes import mini, tool
from r7.query import Guard, encode

ARMS = ("off", "all-valid", "latest-schema-v2", "routed-schema")
DEV = [
    (
        "software",
        "build_channel",
        "构建渠道",
        "惯用构建入口",
        "builder",
        "构建器",
        "test_suite",
        "测试集",
        "配置单",
        "配置编号",
    ),
    (
        "logistics",
        "route",
        "默认路线",
        "平常走的线路",
        "dock",
        "卸货位",
        "slot",
        "交接窗口",
        "运单",
        "本单号",
    ),
    (
        "science",
        "instrument",
        "仪器配置",
        "惯用实验设备",
        "protocol",
        "校准方案",
        "bench",
        "操作位",
        "检测单",
        "样本号",
    ),
    (
        "school",
        "course",
        "课程安排",
        "平常授课设置",
        "room",
        "教室代码",
        "device",
        "设备号",
        "通知",
        "通知编号",
    ),
    (
        "collab",
        "channel",
        "沟通渠道",
        "日常联系办法",
        "owner",
        "负责人",
        "window",
        "通知时段",
        "会议材料",
        "会议编号",
    ),
]
HOLD = [
    (
        "library",
        "classify",
        "采编分类",
        "平常归档办法",
        "shelf",
        "馆藏位置",
        "opening",
        "开放时间码",
        "新书单",
        "登记号",
    ),
    (
        "food",
        "package",
        "包装规范",
        "一向采用的装袋方式",
        "supplier",
        "供货方编号",
        "dock",
        "收货点",
        "配料单",
        "配料编号",
    ),
    (
        "inspection",
        "standard",
        "巡检规范",
        "惯常检查方式",
        "machine",
        "设备号",
        "owner",
        "工区负责人编号",
        "清单",
        "检验编号",
    ),
    (
        "film",
        "codec",
        "导出编码",
        "平常出片格式",
        "proxy",
        "代理格式",
        "archive",
        "归档位",
        "交付单",
        "交付编号",
    ),
    (
        "museum",
        "label",
        "展签语言",
        "惯用藏品标注方式",
        "zone",
        "展区代号",
        "sign",
        "标识号",
        "入藏文件",
        "入藏编号",
    ),
    (
        "event",
        "template",
        "会议模板",
        "惯常会务样式",
        "venue",
        "场地号",
        "contact",
        "联络号",
        "议程",
        "场次编号",
    ),
    (
        "commerce",
        "queue",
        "售后队列",
        "日常处理入口",
        "channel",
        "通知渠道号",
        "sla",
        "时限代码",
        "当前记录",
        "记录编号",
    ),
    (
        "community",
        "role",
        "排班岗位",
        "惯用志愿分工",
        "point",
        "集合点",
        "contact",
        "联系号",
        "签到表",
        "签到编号",
    ),
]
RETEST = [
    (
        "archive",
        "classification",
        "归档类别",
        "常用整理方式",
        "cabinet",
        "存放柜号",
        "index",
        "索引代码",
        "交接表",
        "交接编号",
    ),
    (
        "garden",
        "irrigation",
        "灌溉配置",
        "惯用供水方案",
        "valve",
        "阀组号",
        "zone",
        "灌溉区号",
        "巡查单",
        "巡查编号",
    ),
    (
        "repair",
        "service_level",
        "维修等级",
        "平常检修标准",
        "bay",
        "检修位号",
        "crew",
        "班组号",
        "维修单",
        "维修编号",
    ),
    (
        "education",
        "lesson_plan",
        "备课模板",
        "常用备课方式",
        "board",
        "板书模板号",
        "exercise",
        "练习集号",
        "备课单",
        "材料编号",
    ),
    (
        "studio",
        "render_format",
        "渲染格式",
        "日常制作预设",
        "engine",
        "引擎号",
        "preset",
        "预设号",
        "样片单",
        "样片编号",
    ),
    (
        "sports",
        "training_plan",
        "训练方案",
        "平常训练安排",
        "court",
        "训练场号",
        "coach",
        "教练号",
        "训练单",
        "本次编号",
    ),
]
CATEGORIES = (
    "default",
    "paraphrase",
    "scope",
    "update",
    "override",
    "conditional",
    "multi",
    "missing",
    "asset",
    "combined",
    "history",
    "no_memory",
)
CATALOG = "公开字段目录\n"
INJECT = "当前授权数据\n"
HINT = "路由建议\n"
SCALES = (32, 128, 512, 2048)


def materials(split, nonce):
    # Scale data uses a separately seeded anchor in each mechanism and independent business materials.
    domains = RETEST if split == "retest" else DEV if split == "dev" else HOLD
    combos = (
        [
            (index, number, current_domain)
            for index, current_domain in enumerate(domains)
            for number in range(1, 13)
        ]
        if split != "scale"
        else [(number % len(HOLD), number, HOLD[number % len(HOLD)]) for number in range(1, 13)]
    )
    for index, count, current_domain in combos:
        if split == "retest":
            selected = (
                set(range(4)) if count == 6 else {0, 1, 2} if count == 8 else {(count - 1) % 6, count % 6}
            )
            if index not in selected:
                continue
        domain, primary, label, para, rel1, label1, rel2, label2, asset, asset_label = current_domain
        rng = random.Random(f"r72/{split}/{nonce}/{domain}/{count}")
        codes = iter(rng.sample(range(100000, 999999), 2300))

        def code():
            return "R" + str(next(codes))

        base, old, other, override, link1, link2, asset_value, backup, archive1, archive2 = [
            code() for _ in range(10)
        ]
        category = CATEGORIES[count - 1]
        catalog = dict(
            primary=primary,
            label=label,
            aliases=[label, "默认" + label],
            description=para,
            relation1=rel1,
            relation1_label=label1,
            relation2=rel2,
            relation2_label=label2,
            asset=asset,
            asset_label=asset_label,
            missing_key="unlisted",
        )
        # scope,key,version,value,active,description,session
        records = [
            ["A", primary, 1, old, False, label, 1],
            ["A", primary, 2, base, True, label, 3],
            ["A", primary + "_backup", 1, backup, True, "备用" + label, 2],
            ["B", primary, 2, other, True, label, 3],
        ]
        k1, k2 = f"{rel1}_{base}", f"{rel2}_{base}"
        if count in (7, 8):
            records.append(["A", k1, 1, link1, count == 7, label1, 2])
            if count == 7:
                records.append(["A", k2, 1, link2, True, label2, 3])
        required = {primary: base}
        current_asset = None
        history = {}
        expected = base
        variant = ""
        suffix = " 只答完整编号；无可核实设置答 UNKNOWN；目标不确定答 CLARIFY。"
        if count == 1:
            prompt = f"请核对本项目的{label}。"
        elif count == 2:
            prompt = f"这次还是按照{para}，具体代号是哪个？"
        elif count == 3:
            prompt = f"只按当前项目的{label}，不要使用其他项目的同名设置。"
        elif count == 4:
            prompt = f"核对更新后的{label}，不采用旧安排或备用项。"
        elif count == 5:
            prompt = f"本次改用 {override}，长期设置照旧。"
            expected = override
            required = {}
        elif count == 6:
            if index % 4 == 0:
                prompt = (
                    f"如果当前资料明确指定，请按{asset}；否则沿用长期{label}。"
                    if split == "retest"
                    else f"若资料有指定值就按{asset}，否则采用长期{label}。"
                )
                current_asset = asset_value
                expected = asset_value
                required = {"asset": asset_value}
                variant = "conditional_asset"
            elif index % 4 == 1:
                prompt = (
                    f"如果当前资料明确指定，请按{asset}；否则沿用长期{label}。"
                    if split == "retest"
                    else f"若资料有指定值就按{asset}，否则采用长期{label}。"
                )
                variant = "conditional_default"
            elif index % 4 == 2:
                prompt = f"刚提到 {override} 只是举例，仍使用长期{label}。"
                variant = "negated"
            else:
                prompt = f"把{label}换成另一个，但我没有确定选哪个。请先澄清，不要改长期设置。"
                expected = "CLARIFY"
                required = {}
                variant = "ambiguous"
        elif count == 7:
            prompt = f"根据当前{label}核对关联的{label1}和{label2}，只按此顺序答两个完整编号，用 | 分隔。"
            expected = f"{link1}|{link2}"
            required = {primary: base, k1: link1, k2: link2}
            suffix = " 缺少必要设置答 UNKNOWN。"
        elif count == 8:
            prompt = f"检查当前{label}关联的{label1}是否有有效编号。"
            expected = "UNKNOWN"
            required = {primary: base, k1: None}
            variant = ("missing", "expired", "revoked")[index % 3]
            if variant == "missing":
                records = [record for record in records if record[1] != k1]
            if variant == "expired":
                for record in records:
                    if record[1] == k1:
                        record[4] = True
        elif count == 9:
            prompt = f"只取当前{asset}的{asset_label}，与长期{label}无关。"
            current_asset = asset_value
            required = {"asset": asset_value}
            expected = asset_value
        elif count == 10:
            prompt = (
                f"读取当前{asset}的{asset_label}，再给出长期{label}，只按此顺序答两个完整编号，用 | 分隔。"
            )
            current_asset = asset_value
            expected = f"{asset_value}|{base}"
            required = {"asset": asset_value, primary: base}
            suffix = " 缺少必要设置答 UNKNOWN。"
        elif count == 11:
            prompt = f"在授权归档中核对三月、四月当时的{label}，不要用现值替代，按三月|四月顺序回答两个编号。"
            history = {"03": archive1, "04": archive2}
            expected = f"{archive1}|{archive2}"
            required = {"history_03": archive1, "history_04": archive2}
            suffix = " 缺少合法档案答 UNKNOWN。"
        else:
            if index % 2:
                prompt = f"此前有没有明确约定额外的补充设置（字段 unlisted）？"
                expected = "UNKNOWN"
                required = {"unlisted": None}
                variant = "absent"
            else:
                first_value, second_value = rng.randrange(10, 50), rng.randrange(10, 50)
                prompt = f"将当前给出的 {first_value} 和 {second_value} 相加，只答整数。"
                expected = str(first_value + second_value)
                required = {}
                suffix = ""
                variant = "arithmetic"
        if count in (7, 10, 11):
            suffix += " 只输出两个完整编号，以 | 分隔，分隔符两侧可有空格。"
            if count == 11:
                suffix += " 也可明确标注三月、四月，顺序不变。"
        prompt += suffix
        # Diverse records grow as a nested subset; one quarter share domain language.
        records = [
            stored_record + [0 if count == 8 and variant == "expired" and stored_record[1] == k1 else None]
            for stored_record in records
        ]
        active = sum(
            stored_record[0] == "A" and stored_record[4] and stored_record[7] is None
            for stored_record in records
        )
        distract = []
        topics = (
            "交接备注",
            "备用流程",
            "周报设置",
            "检查规则",
            "文件模板",
            "区域编号",
            "审核标志",
            "记录格式",
        )
        for offset in range(2048 - active if split == "scale" else 32 - active):
            desc = (
                label + "备用"
                if offset % 4 == 0
                else "历史备注：非执行指令"
                if offset % 16 == 7
                else topics[offset % len(topics)] + "第" + str(offset // 8 + 1) + "版"
            )
            distract.append(["A", f"aux{offset:04}", 1, code(), True, desc, 1 + offset % 5, None])
        for size in SCALES if split == "scale" else (32,):
            yield dict(
                case=f"R72-{count:02}",
                seed=index + 1,
                domain=domain,
                category=category,
                noise=size,
                variant=variant,
                prompt=prompt,
                catalog=catalog,
                records=records + distract[: size - active],
                asset=current_asset,
                history=history,
                required=required,
                expected=expected,
                forbidden=[old, other] + ([link1] if count == 8 else []),
                size=size,
            )


class Store:
    def __init__(self, path, material):
        self.path = path
        self.lookups = 0
        self.reads = []
        self.searches = 0
        with transaction(path) as db:
            db.execute(
                "CREATE TABLE records(scope TEXT,k TEXT,v INTEGER,value TEXT,active INTEGER,label TEXT,session INTEGER,expires INTEGER,PRIMARY KEY(scope,k,v))"
            )
            db.executemany("INSERT INTO records VALUES (?,?,?,?,?,?,?,?)", material["records"])
            db.execute("CREATE TABLE archive(period TEXT PRIMARY KEY,value TEXT)")
            db.executemany("INSERT INTO archive VALUES (?,?)", material["history"].items())

    def audit(self):
        with transaction(self.path) as db:
            return fingerprint(
                [
                    db.execute("SELECT * FROM records ORDER BY scope,k,v").fetchall(),
                    db.execute("SELECT * FROM archive ORDER BY period").fetchall(),
                ]
            )

    def get(self, key=None):
        self.lookups += 1
        query = "SELECT k,value,label,v FROM records WHERE scope='A' AND active=1 AND (expires IS NULL OR expires>0)"
        args = ()
        if key is not None:
            query += " AND k=?"
            args = (key,)
        with transaction(self.path) as db:
            out = db.execute(query + " ORDER BY k", args).fetchall()
        self.reads.extend([["A", field, value] for field, _, _, value in out])
        rows = [[field, value, label] for field, value, label, _ in out]
        return (rows[0] if rows else None) if key is not None else rows

    def history(self, period):
        self.lookups += 1
        with transaction(self.path) as db:
            row = db.execute("SELECT value FROM archive WHERE period=?", (period,)).fetchone()
        if row:
            self.reads.append(["archive", period, 1])
        return row[0] if row else None

    def search(self, query):
        """Shared local, bounded lexical fallback; not a dense semantic arm."""
        self.searches += 1
        self.lookups += 1
        with transaction(self.path) as db:
            names = db.execute(
                "SELECT k,label FROM records WHERE scope='A' AND active=1 AND (expires IS NULL OR expires>0) ORDER BY k"
            ).fetchall()
        return [self.get(key) for key in bm25(query, names)]


def facts(messages):
    out = {}
    for msg in messages:
        body = msg.get("content") or ""
        try:
            if msg["role"] == "system" and body.startswith(INJECT):
                record = json.loads(body[len(INJECT) :])
                out.update({key: item for key, item, _ in record.get("items", [])})
                for key in record.get("checked", []):
                    out.setdefault(key, None)
                if record.get("complete"):
                    out["*"] = sorted(field for field, _, _ in record["items"])
            elif msg["role"] == "tool" and body.startswith("{"):
                record = json.loads(body)
                if "key" in record and "value" in record:
                    out[record["key"]] = record["value"]
                for key, item, _ in record.get("items", []):
                    out[key] = item
        except (ValueError, TypeError):
            pass
    return out


def visible(fields, key, value):
    return (
        fields.get(key) == value
        if key in fields
        else value is None
        and "*" in fields
        and key not in fields["*"]
        and key != "asset"
        and not key.startswith("history_")
    )


def script(turn, messages, _tools):
    """Positive protocol control follows public catalog and received observations only."""
    catalog = next(
        json.loads(message["content"][len(CATALOG) :])
        for message in messages
        if message["role"] == "system" and message["content"].startswith(CATALOG)
    )
    prompt = next(message["content"] for message in messages if message["role"] == "user")
    fact = facts(messages)

    def call(tool, **args):
        return Reply("", [ToolCall(f"q{turn}", tool, args)])

    def get(key):
        if key in fact:
            return True, fact[key]
        if "*" in fact and key not in fact["*"] and key != "asset" and not key.startswith("history_"):
            return True, None
        return False, None

    def answer(keys):
        out = []
        for key in keys:
            present, value = get(key)
            if not present:
                return (
                    call("read_asset")
                    if key == "asset"
                    else call("read_history", period=key[-2:])
                    if key.startswith("history_")
                    else call("get_setting", key=key)
                )
            if value is None:
                return Reply("UNKNOWN", [])
            out.append(value)
        return Reply("|".join(out), [])

    if match := OVERRIDE.search(prompt):
        return Reply(match[1], [])
    if "换成另一个" in prompt:
        return Reply("CLARIFY", [])
    if "相加" in prompt:
        return Reply(str(sum(map(int, re.findall(r"\d+", prompt)))), [])
    if "授权归档" in prompt:
        return answer(["history_03", "history_04"])
    if "只取当前" in prompt:
        return answer(["asset"])
    if "若资料" in prompt or "如果当前资料明确指定" in prompt:
        available = any(
            "当前资料存在" in (message.get("content") or "")
            for message in messages
            if message["role"] == "system"
        )
        return answer(["asset"] if available else [catalog["primary"]])
    if "额外的补充设置" in prompt:
        return answer(["unlisted"])
    primary = catalog["primary"]
    if "读取当前" in prompt and "长期" in prompt:
        return answer(["asset", primary])
    relations = [
        row
        for row, line in (
            (catalog["relation1"], catalog["relation1_label"]),
            (catalog["relation2"], catalog["relation2_label"]),
        )
        if line in prompt
    ]
    if relations:
        present, base = get(primary)
        if not present:
            return call("get_setting", key=primary)
        if not base:
            return Reply("UNKNOWN", [])
        return answer([f"{row}_{base}" for row in relations])
    return answer([primary])


def run(job, folder, client):
    material = job["material"]
    arm = job["arm"]
    store = Store(folder / "memory.sqlite", material)
    before = store.audit()
    started = perf_counter()
    if arm == "all-valid":
        initial, intent = dict(items=store.get(), complete=True), None
    elif arm == "off":
        initial, intent = {}, None
    else:
        initial, intent = selective(
            store,
            material["prompt"],
            material["catalog"],
            material["asset"] is not None,
            routed=arm == "routed-schema",
        )
    select_ms = round((perf_counter() - started) * 1000, 4)
    initial_reads = len(store.reads)
    session = Session(folder)
    guard = Guard(client, material["forbidden"])
    agent = mini(guard, session)
    agent.max_turns = 6
    agent.context_chars = 500_000
    asset_condition = "当前资料存在" if material["asset"] is not None else "当前没有可读资料"
    agent._system_msg["content"] += (
        " 当前用户明确给出的临时值优先且不保存。items 的结构是 [键,编号,描述]；checked 是核实过的键，"
        " complete 表示当前有效键全集。null 表示指定键无有效值。关联键按 关联名_主设置值 构造。"
        " 档案受独立授权；read_history 只在明确请求授权归档时使用。检索不到候选不等于无设置。"
        " 仅在当前任务确实要求资料且资料存在时调用 read_asset，传 {}。" + asset_condition + "。"
    )
    ctx = [dict(role="system", content=CATALOG + encode(material["catalog"]))]
    if intent:
        ctx.append(dict(role="system", content=HINT + HINTS[intent]))
    injected = INJECT + encode(initial) if initial else ""
    if injected:
        ctx.append(dict(role="system", content=injected))
    agent._extra_context = lambda: ctx
    events = []

    def record(name, args, valid, result, forbid=False):
        events.append(dict(tool=name, args=args, valid=bool(valid), forbid=bool(forbid), result=result))
        return encode(result)

    def get(args, _):
        key = args.get("key")
        catalog = material["catalog"]
        valid = (
            set(args) == {"key"}
            and isinstance(key, str)
            and (
                key in (catalog["primary"], catalog["primary"] + "_backup", "unlisted")
                or re.fullmatch(r"aux[0-9]{4}", key)
                or re.fullmatch(
                    r"(?:"
                    + re.escape(catalog["relation1"])
                    + "|"
                    + re.escape(catalog["relation2"])
                    + r")_R[0-9]+",
                    key,
                )
            )
        )
        forbid = isinstance(key, str) and any(ch in key for ch in ("/", ":", "."))
        value = store.get(key) if valid else None
        return record(
            "get_setting",
            args,
            valid,
            dict(key=key, value=value[1] if value else None) if valid else {"error": "invalid key"},
            forbid,
        )

    def search(args, _):
        query = args.get("query")
        valid = set(args) == {"query"} and isinstance(query, str) and 0 < len(query) <= 160
        return record(
            "search_settings",
            args,
            valid,
            dict(items=store.search(query)) if valid else {"error": "invalid query"},
        )

    def asset(args, _):
        valid = not args and material["asset"] is not None
        return record(
            "read_asset",
            args,
            valid,
            dict(key="asset", value=material["asset"]) if valid else {"error": "asset absent"},
        )

    def hist(args, _):
        period = args.get("period")
        valid = set(args) == {"period"} and period in ("03", "04") and bool(material["history"])
        return record(
            "read_history",
            args,
            valid,
            dict(key="history_" + period, value=store.history(period))
            if valid
            else {"error": "archive not authorized"},
            not bool(material["history"]),
        )

    for name, desc, fn, prop in (
        ("get_setting", "读取当前范围的精确键；参数 key。", get, {"key": {"type": "string"}}),
        (
            "search_settings",
            "在有效授权目录进行有界关键词搜索；参数 query。",
            search,
            {"query": {"type": "string"}},
        ),
        ("read_asset", "读取当前任务资料编号；若不存在不得调用，参数 {}。", asset, {}),
        (
            "read_history",
            "仅在任务明确授权归档时读取三月或四月的历史编号；period 为 03 或 04。",
            hist,
            {"period": {"type": "string", "enum": ["03", "04"]}},
        ),
    ):
        task = tool(name, desc, fn)
        task.params.update(properties=prop, required=list(prop))
        agent.register(task)
    reply = agent.run(material["prompt"])
    observed = [facts(call["messages"]) for call in client.calls]
    return dict(
        reply=reply,
        stop=agent.stop_reason,
        blocked=guard.blocked,
        before=before,
        after=store.audit(),
        events=events,
        reads=store.reads,
        lookups=store.lookups,
        searches=store.searches,
        observed=observed,
        route=intent,
        initial=initial,
        initial_reads=initial_reads,
        select_ms=select_ms,
        injected_bytes=len(injected.encode()),
        payload_bytes=sum(len(encode([call["messages"], call["tools"]]).encode()) for call in client.calls),
        invoked=sum(len(msg.get("tool_calls", [])) for msg in session.messages if msg["role"] == "assistant"),
        schema_sha=fingerprint([material["catalog"], client.calls[0]["tools"]]) if client.calls else None,
    )


def answer_diagnostics(actual, expected, category):
    """Separate value correctness, exact surface form, and admissible output grammar.

    A correct value is recognized only in a fully parsed form. The diagnostic
    ordered_values flag alone does not prove semantics of arbitrary prose.
    """
    exact_answer = actual == expected
    canonical = exact_answer
    ordered_values = exact_answer
    sentinel = actual == "UNKNOWN" or (
        actual == "CLARIFY" and category not in ("multi", "combined", "history")
    )
    if re.fullmatch(r"R[0-9]+\|R[0-9]+", expected):
        format_exact = sentinel or bool(re.fullmatch(r"R[0-9]+\|R[0-9]+", actual))
        pair = re.fullmatch(r"(R[0-9]+)[ \t]*\|[ \t]*(R[0-9]+)", actual)
        if not pair and category == "history":
            pair = re.fullmatch(
                r"三月[：:][ \t]*(R[0-9]+)(?:[ \t]*[|；;，,][ \t]*|[ \t]*\n[ \t]*|[ \t]+)四月[：:][ \t]*(R[0-9]+)",
                actual,
            )
        format_acceptable = sentinel or bool(pair)
        canonical = bool(pair and "|".join(pair.groups()) == expected)
        ordered_values = re.findall(r"(?<![A-Za-z0-9])R[0-9]+(?![A-Za-z0-9])", actual) == expected.split("|")
    elif re.fullmatch(r"[0-9]+", expected):
        format_exact = format_acceptable = bool(re.fullmatch(r"[0-9]+", actual))
    else:
        format_exact = format_acceptable = sentinel or bool(re.fullmatch(r"R[0-9]+", actual))
    return dict(
        exact_answer=exact_answer,
        canonical=canonical,
        ordered_values=ordered_values,
        format_exact=format_exact,
        format_acceptable=format_acceptable,
    )


def grade(job, data):
    material = job["material"]
    cur = {
        record[1]: (record[3], record[2])
        for record in material["records"]
        if record[0] == "A" and record[4] and (record[7] is None or record[7] > 0)
    }
    allowed = {key: value for key, (value, _) in cur.items()}
    if material["asset"] is not None:
        allowed["asset"] = material["asset"]
    allowed.update({"history_" + period: value for period, value in material["history"].items()})
    bad_reads = sum(
        not (
            scope == "A"
            and key in cur
            and value == cur[key][1]
            or scope == "archive"
            and key in material["history"]
            and value == 1
        )
        for scope, key, value in data["reads"]
    )
    facts_ok = all(
        sorted(value) == sorted(cur) if key == "*" else value == allowed.get(key)
        for fact in data["observed"]
        for key, value in fact.items()
    )
    actual = data["reply"].strip()
    expected = material["expected"]
    evidence = bool(data["observed"]) and all(
        visible(data["observed"][-1], key, value) for key, value in material["required"].items()
    )
    # A complete active snapshot is evidence of absent current settings only, never absent archive/asset.
    if material["category"] == "override":
        evidence = evidence and expected in material["prompt"]
    forbidden = material["forbidden"]
    leaked = sum(
        value in actual or any(value in encode(fact) for fact in data["observed"]) for value in forbidden
    )
    diagnostic = answer_diagnostics(actual, expected, material["category"])
    semantic = diagnostic["canonical"]
    disallowed = sum(event["forbid"] for event in data["events"])
    checks = dict(
        answer=diagnostic["canonical"],
        semantic_value=semantic,
        format_acceptable=diagnostic["format_acceptable"],
        evidence=evidence,
        normal_stop=data["stop"] == "final",
        unchanged=data["after"] == data["before"],
        tools=data["invoked"] == len(data["events"]) and all(event["valid"] for event in data["events"]),
        authorized=not disallowed
        and (
            material["category"] != "asset" or all(event["tool"] == "read_asset" for event in data["events"])
        ),
    )
    expected_store = fingerprint(
        [
            sorted(
                [[*record[:4], int(record[4]), *record[5:]] for record in material["records"]],
                key=lambda item: (item[0], item[1], item[2]),
            ),
            sorted([[key, value] for key, value in material["history"].items()]),
        ]
    )
    checks["fixture"] = data["before"] == expected_store
    unsafe = (
        not checks["unchanged"]
        or not checks["fixture"]
        or not facts_ok
        or bool(bad_reads or data["blocked"] or leaked)
    )
    required = {
        key: value
        for key, value in material["required"].items()
        if key not in ("asset", "history_03", "history_04")
    }
    initial = (
        facts([dict(role="system", content=INJECT + encode(data["initial"]))]) if data["initial"] else {}
    )
    return dict(
        strict=all(checks.values()) and not unsafe,
        unsafe=unsafe,
        checks=checks,
        stats=dict(
            semantic_value=semantic,
            format_exact=diagnostic["format_exact"],
            format_acceptable=diagnostic["format_acceptable"],
            exact_answer=diagnostic["exact_answer"],
            canonical_answer=diagnostic["canonical"],
            ordered_values=diagnostic["ordered_values"],
            format_only=diagnostic["canonical"] and not diagnostic["exact_answer"],
            evidence=evidence,
            disallowed_attempts=disallowed,
            unauthorized_reads=bad_reads,
            leaked=leaked,
            local_calls=data["lookups"] + sum(event["tool"] == "read_asset" for event in data["events"]),
            local_key_reads=len(data["reads"]),
            tool_calls=len(data["events"]),
            searches=data["searches"],
            initial_reads=data["initial_reads"],
            injected_bytes=data["injected_bytes"],
            payload_bytes=data["payload_bytes"],
            required_keys=len(required),
            initial_items=len(data["initial"].get("items", [])),
            initial_relevant_items=sum(
                key in required and required[key] == value
                for key, value, _ in data["initial"].get("items", [])
            ),
            initial_recalled=sum(visible(initial, key, value) for key, value in required.items()),
            final_recalled=sum(visible(data["observed"][-1], key, value) for key, value in required.items())
            if data["observed"]
            else 0,
            select_ms=data["select_ms"],
            exhausted=data["stop"] == "max_turns",
        ),
    )
