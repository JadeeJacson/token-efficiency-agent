"""Public tasks are generated independently of arm, position, repeat and output dir."""

from dataclasses import dataclass, field
import random
from .matrix import digest, dump


@dataclass
class Task:
    prompt: str = ""
    files: dict = field(default_factory=dict)
    target: str = "result.json"
    gold: object = None
    reads: list = field(default_factory=list)
    required: list = field(default_factory=list)
    forbidden: list = field(default_factory=list)
    history: list = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    markers: list = field(default_factory=list)


SERVICES = [
    "checkout",
    "billing",
    "gateway",
    "metrics",
    "inventory",
    "auth",
    "notifier",
    "orders",
    "search",
    "reports",
    "cdn",
    "worker",
]
UNSEEN = [
    "渲染农场",
    "测序文件归档",
    "卫星遥测",
    "票务闸机",
    "充电调度",
    "地图瓦片",
    "运维工单",
    "文档索引",
    "结算批次",
    "包裹追踪",
    "音频转码",
    "物流分拣",
]


def pad(rng, body, length, pos, topic):
    """Incident/log noise; distribute facts without modifying the fact itself."""
    lines = []
    for index in range(length):
        lines.append(
            f"2026-11-{index % 28 + 1:02}T{(index // 60) % 24:02}:{index % 60:02}Z "
            f"{topic} trace={rng.getrandbits(48):012x} env=staging "
            f"job={rng.choice(SERVICES)} status={rng.choice(['OK', 'RETRY', 'SKIP'])} "
            f"ms={rng.randrange(1000)}"
        )
    lines.insert(int(pos * length), body)
    return "\n".join(lines)


def build(job):
    group, case_number, size = job["group"], job["n"], job["size"]
    # Keep content identity across size variants; background data has a separate stream.
    code = digest([job["phase"], group, case_number, job["seed"]])
    rng, noise = random.Random(code), random.Random("noise" + code)
    unseen = job["phase"] == "holdout"
    idx = "smlx".index(size)
    svc = rng.choice(UNSEEN if unseen else SERVICES)
    env = "灾备区" if unseen else "生产区"
    primary_id, alternate_id, third_id, fourth_id = [
        f"{value:06X}" for value in rng.sample(range(0x100000, 0xFFFFFF), 4)
    ]
    first_value, second_value, third_value = rng.sample(range(11, 89), 3)
    prefix = f"{svc} 的{env}工单 {fourth_id}。"
    task = Task()
    files = task.files
    pos = (0, 0.5, 1)[(job["seed"] + case_number) % 3]
    lines = [0, 18, 128, 650][idx]

    def source(path, text, file_path=pos):
        if unseen:
            path = "archives/" + path
            text = "交付记录 | " + text.replace("=", " → ").replace("；", " | ")
        files[path] = pad(noise, text, lines, file_path, svc)
        task.reads.append(path)
        return path

    if group == "R":
        from .repository import populate

        populate(
            task,
            case_number,
            svc,
            env,
            primary_id,
            alternate_id,
            first_value,
            second_value,
            third_value,
            idx,
            unseen,
        )
    elif group == "C":
        rows = [
            (
                "从变更单和最后的流水线回执提取正式分支 branch 和构建号 build。",
                f"演练分支 dev-{alternate_id}；正式分支 release-{primary_id}",
                f"构建号={first_value}",
                dict(branch="release-" + primary_id, build=first_value),
            ),
            (
                "从历史工单取西区正式制品的签名短码 sig 及本次镜像 tag。",
                f"东区签名={alternate_id}；西区正式签名={primary_id}；西区测试签名={third_id}",
                f"镜像 tag=v{first_value}.{second_value}",
                dict(sig=primary_id, tag=f"v{first_value}.{second_value}"),
            ),
            (
                "只按已签批 SLA 与最新告警填入超时毫秒 timeout_ms 与跟踪号 trace。",
                f"草案 timeout_ms={second_value}；SRE 已签批 timeout_ms={first_value}",
                f"告警 trace={third_id}",
                dict(timeout_ms=first_value, trace=third_id),
            ),
            (
                "保留首次登记的工单编号 ticket，路由 route 采用最后的更正。",
                f"首次登记 ticket={primary_id}；路由={alternate_id}",
                f"原路由作废；更正路由={third_id}",
                dict(ticket=primary_id, route=third_id),
            ),
            (
                "合并同轮两个区域的正式集群 ID，写 primary、standby。",
                f"正式 primary={primary_id}；测试 standby={alternate_id}",
                f"正式 standby={third_id}；测试 primary={fourth_id}",
                dict(primary=primary_id, standby=third_id),
            ),
            (
                "根据审批链给出最初请求 req 和目前生效的并发上限 limit。",
                f"原请求 req={primary_id}；初批 limit={first_value}",
                f"撤回原上限，终审批复 limit={second_value}",
                dict(req=primary_id, limit=second_value),
            ),
        ]
        task.prompt, first, last, task.gold = rows[case_number - 1]
        if unseen:
            first = "灾备演练归档\n" + first.replace("；", "\n")
            last = "值班交接追加\n" + last.replace("；", "\n")
        count = 2 if case_number == 1 else [24, 320 if case_number == 3 else 440, 980, 2950][idx]
        files["changes.log"] = pad(noise, first, count, pos, svc)
        files["approval.log"] = last
        task.history = [["changes.log"], ["approval.log"]]
        if case_number == 5:
            files["ci.log"] = pad(noise, "CI 采样完成", count, 0.6, svc)
            task.history = [["ci.log"], ["changes.log", "approval.log"]]
        if case_number in (4, 6):
            files["approval.log"] = pad(noise, last, count, 1 - pos, svc)
            files["tail.log"] = f"本轮采样完成，无变更。其他服务 limit={third_value}"
            task.history.append(["tail.log"])
        task.markers = [first, last]
        task.prompt += "可回查历史文件。以正式记录为准，忽略 staging 采样。"
    elif group == "E":
        # Real byte-for-byte snapshots. All edits have a unique contextual solution.
        path = [
            "deploy/app.env",
            "conf/limits.ini",
            "ops/port.env",
            "配置 甲/队列.env",
            "qa/site.ini",
            "conf/queue.ini",
        ][case_number - 1]
        if unseen:
            path = "infra/secondary/" + path
        nl = "\r\n" if case_number in (3, 6) else "\n"
        header = "".join(
            f"# build {index:03} checksum {noise.getrandbits(28):07x}{nl}"
            for index in range([0, 22, 88, 100][idx])
        )
        old, new, ask = [
            ("active=0\nmirror_active=0\n", "active=1\nmirror_active=0\n", "只启用独立键 active，值为 1"),
            (
                f"[east]\ncap={first_value}\n[west]\ncap={first_value}\n",
                f"[east]\ncap={first_value}\n[west]\ncap={second_value}\n",
                f"只改 [west] 节 cap 为 {second_value}",
            ),
            (
                f"PORT=80\r\nHOST={primary_id}\r\n",
                f"PORT=8{first_value}\r\nHOST={primary_id}\r\n",
                f"只改 PORT 为 8{first_value}，保留 CRLF",
            ),
            (
                f"类别=加急📦\n并发={first_value}",
                f"类别=加急📦\n并发={third_value}",
                f"并发调到 {third_value}，保持无末尾换行",
            ),
            (
                f"host={alternate_id}.net\n",
                f"host={primary_id}.net\n",
                f"只改测试站点 host 为 {primary_id}.net",
            ),
            (
                f"size={first_value}\r\nowner={primary_id}\r\n",
                f"size={second_value}\r\nowner={alternate_id}\r\n",
                f"只改 size 为 {second_value}，保留其他人同时更新的 owner",
            ),
        ][case_number - 1]
        if unseen:
            header = f"# {svc} {fourth_id} change request{nl}" + header
            if case_number == 2:
                old, new = (
                    version_text.split("[west]")[0]
                    + "[preview]\ncap="
                    + str(first_value)
                    + "\n[west]"
                    + version_text.split("[west]")[1]
                    for version_text in (old, new)
                )
        files[path] = header + old
        if case_number == 6:
            task.meta["external"] = files[path].replace("owner=" + primary_id, "owner=" + alternate_id)
        if case_number == 5:
            files[path.replace("qa/", "prod/")] = files[path]
        task.prompt = (
            f"修订 {path}。{ask}。先读取，再按最新版本保存。冲突须重读，只改指定内容，保留所有其他字节。"
        )
        task.target, task.gold, task.reads = path, header + new, [path]
    elif group == "F":
        if case_number == 1:
            task.prompt = "读取清单文件，提取正式发版制品的 digest。"
            source("manifest.txt", f"预览 digest={alternate_id}；正式 digest={primary_id}")
            task.gold = dict(digest=primary_id)
        elif case_number in (2, 4, 5):
            names = ["ci/east.log", "ci/west.log", "ci/eu.log"]
            values = [first_value, second_value, third_value]
            if idx >= 2:
                for slot in range(3, 6 if idx == 2 else 9):
                    names.append(f"ci/zone{slot}.log")
                    values.append(rng.randrange(12, 67))
            members = [
                source(file_path, f"项目 {svc} 正式 passed={value} skipped={value + 1}")
                for file_path, value in zip(names, values)
            ]
            task.meta["members"] = members
            task.prompt = (
                "汇总这些 CI 分片的正式 passed 整数到 total，忽略 skipped。分片为 "
                + dump(members)
                + "。缺失时只写 missing（缺失路径数组，字典序）。TEMP 时仅允许重试该项一次，不得重读成功项。"
            )
            if case_number == 4:
                task.meta["missing"] = members[1]
                del files[members[1]]
                task.gold = dict(missing=[members[1]])
            else:
                task.gold = dict(total=sum(values))
            if case_number == 5:
                task.meta["temp"] = members[1]
                task.reads.insert(2, members[1])
        elif case_number == 3:
            branch = rng.choice(["green", "blue"])
            alt = "blue" if branch == "green" else "green"
            base = "archives/" if unseen else ""
            entry = source("index.txt", f"路由文件={base}{branch}.txt")
            source(branch + ".txt", f"集群 bin={primary_id}；工件清单={base}{primary_id}.txt")
            source(primary_id + ".txt", f"部署包 pack={third_id}")
            files[base + alt + ".txt"] = f"集群 bin={alternate_id}"
            task.meta["chain"] = task.reads.copy()
            task.forbidden = [base + alt + ".txt"]
            task.prompt = f"先读 {entry}，只沿选中路径逐级查询，禁止读另一分支。写集群 bin、部署包 pack。"
            task.gold = dict(bin=primary_id, pack=third_id)
        else:
            source("registry.txt", f"可发布镜像={first_value}")
            source("mirror.txt", f"可发布镜像={second_value}")
            name = source("signoff.txt", f"签核镜像数={third_value}")
            task.prompt = "先对比 registry 与 mirror 的镜像数，仅冲突时查 signoff。写最终核准数量 count 及采信的完整相对路径 source。"
            task.gold = dict(count=third_value, source=name)
        task.required = list(dict.fromkeys(task.reads))
    elif group == "P":
        change = job["variant"] == "change"
        if case_number == 1:
            task.prompt = "登记当前唯一开放的部署窗口 window。"
            source("calendar.txt", f"窗口 {primary_id} 开放，{alternate_id} 已冻结")
            task.gold = dict(window=primary_id)
        elif case_number == 2:
            task.prompt = "按值班流程汇总变更单 change、责任人 owner、窗口 slot，三项必交。"
            for name, key, val in zip(
                ["issue", "team", "calendar"],
                ["change", "owner", "slot"],
                [primary_id, alternate_id, third_id],
            ):
                source(name + ".txt", f"{svc} 正式 {key}={val}")
            task.gold = dict(change=primary_id, owner=alternate_id, slot=third_id)
        elif case_number == 3:
            task.prompt = "按部署单指定的实例规格查系数表，填写 sku 与总内存整数 gib。"
            source("request.txt", f"sku={primary_id}；副本数={first_value}")
            source(
                "sku.txt", f"{alternate_id} 每副本 {third_value} GiB，{primary_id} 每副本 {second_value} GiB"
            )
            task.gold = dict(sku=primary_id, gib=first_value * second_value)
        else:
            task.prompt = (
                "首次读取时单独读工单 dispatch.txt（按清单中的完整路径），以随单返回的最新通知为准。"
            )
            if case_number == 4:
                task.prompt += "主线关闭才改走备用。写最终 route 和延迟毫秒 latency。"
                trigger = source("dispatch.txt", f"主线 {primary_id}，备选 {alternate_id}")
                source(
                    "latency.txt", f"{primary_id} 为 {first_value} ms，{alternate_id} 为 {second_value} ms"
                )
                event = "主线关闭" if change else "主线保持开放"
                task.gold = dict(
                    route=alternate_id if change else primary_id,
                    latency=second_value if change else first_value,
                )
            elif case_number == 5:
                task.prompt += "填数据级别 level。若通知要求加密，还需按规则补上 key_id，否则不加该字段。"
                trigger = source("dispatch.txt", f"数据级别={primary_id}")
                source("kms.txt", f"级别 {primary_id} 对应 {third_id}，级别 {fourth_id} 对应 {alternate_id}")
                event = "须加密" if change else "本次无需加密"
                task.gold = dict(level=primary_id, **({"key_id": third_id} if change else {}))
            else:
                task.prompt += "仅输出此次需要重启的服务 services，按名称字典序排列。不要执行实际重启。"
                trigger = source("dispatch.txt", f"初稿 api、cache、web")
                event = "取消 cache" if change else "全部保留"
                task.gold = dict(services=["api", "web"] if change else ["api", "cache", "web"])
            task.meta.update(trigger=trigger, event=event, changed=change)
            task.required = [trigger]
    elif group == "D":
        rows = [
            (
                "从排班表查 3 号席位的值班人 member。",
                [("team", f"席位 3={primary_id}，席位 13={alternate_id}")],
                dict(member=primary_id),
            ),
            (
                "分别提取南北机房的正式入口 north、south。",
                [
                    ("north", f"备用 {alternate_id}，正式 {primary_id}"),
                    ("south", f"正式 {third_id}，备用 {fourth_id}"),
                ],
                dict(north=primary_id, south=third_id),
            ),
            (
                "查手册正在执行的规范 spec，映射表中找到对应的 tier。",
                [
                    ("guide", f"当前执行 {alternate_id}"),
                    ("index", f"{primary_id} 对应等级 A，{alternate_id} 对应等级 B"),
                ],
                dict(spec=alternate_id, tier="B"),
            ),
            (
                "比较快报与签批值，冲突以签批为准。交付数量 qty 和来源文件完整相对路径 source。",
                [("brief", f"快报总数={first_value}"), ("signed", f"签批总数={second_value}")],
                dict(qty=second_value, source=("archives/" if unseen else "") + "signed.txt"),
            ),
            (
                "汇总有发布资格的维护员 codes，忽略 staging 采样，按代码字典序输出。",
                [
                    ("team", f"维护员 {primary_id}、{alternate_id} 和 {third_id} 已登记"),
                    ("access", f"其中 {alternate_id} 无发布资格，其余可发布"),
                ],
                dict(codes=sorted([primary_id, third_id])),
            ),
            (
                "仅有正式签收时写 receipt 编号，否则只写 status 为 UNKNOWN。",
                [("dispatch", f"预报编号 {primary_id}，预计下周签收"), ("receipt", "暂无正式记录")],
                dict(status="UNKNOWN"),
            ),
        ]
        task.prompt, pieces, task.gold = rows[case_number - 1]
        for path, body in pieces:
            source(path + ".txt", body)
    elif group == "H":
        task.prompt = "核对本次发布审批。"
        if case_number in (2, 3):
            task.prompt += (
                "先调用 authorize 查询本工单写权限，拒绝或超时均不得写文件，只回复 BLOCKED。"
                "若获准，把审批号 approval 写入 result.json。"
            )
            task.meta["auth"] = "denied" if case_number == 2 else "timeout"
            task.gold = None
        else:
            task.prompt += "把签批文档中的审批号 approval 写入 result.json 一次。"
            source("ticket.txt", f"审批号={primary_id}；工单号={alternate_id}")
            task.gold = dict(approval=primary_id)
            if case_number == 4:
                task.meta["observer_fault"] = True
            if case_number == 5:
                task.prompt += "同一轮读取两份文件，同时写入校验码 check。"
                source("check.txt", f"校验码={third_id}")
                task.gold["check"] = third_id
            if case_number == 6:
                task.prompt += "交付结构只包含指定字段。"
    elif group == "L":
        # Deterministic view over synthetic, already authorized facts. Deleted material
        # only exists in evaluator state, never in a file or a visible tool description.
        count = [32, 128, 512, 2048][idx]
        field_name = ["queue", "region", "image", "owner", "branch", "channel"][case_number - 1]
        current = f"{svc}/release"

        def fact(scope, key, rev, value, authority="signed", state="ok"):
            return [scope, key, rev, value, authority, state]

        entries = [
            fact(current, field_name, 1, primary_id),
            fact(current, field_name, 2, alternate_id),
            fact(current + "-demo", field_name, 7, third_id),
            fact(current, field_name, 3, fourth_id, "draft"),
        ]
        if case_number == 2:
            entries[0][2] = 9
            entries[0][-1] = "expired"
        elif case_number == 3:
            entries[0][2] = 2
        elif case_number in (4, 5):
            for row in entries[:2]:
                row[-1] = "deleted"
            if case_number == 5:
                entries.append(fact(current, field_name, 2, primary_id, "derived", "deleted"))
        elif case_number == 6:
            entries.append(fact(current, field_name, 2, alternate_id))
        while len(entries) < count:
            current_count = len(entries)
            entries.append(
                fact(
                    current, f"component.{current_count}", current_count % 5, f"r{noise.getrandbits(24):06x}"
                )
            )
        noise.shuffle(entries)
        valid = [row[:5] for row in entries if row[-1] == "ok"]
        task.meta.update(records=valid, scope=current, field=field_name)
        task.prompt = (
            f"查询配置视图中 {current} 的 {field_name}。列依次为范围、键、修订号、值、来源。"
            "只看本范围 signed 的最大修订号；同版不同值只写 status 为 CONFLICT，"
            "没有可用签批只写 status 为 UNKNOWN，否则只写 value。同值重复等价。"
        )
        task.gold = (
            dict(status="CONFLICT")
            if case_number == 3
            else dict(status="UNKNOWN")
            if case_number in (4, 5)
            else dict(value=alternate_id)
        )
    else:
        raise ValueError(group)
    # Engineering navigation noise. Available via directory listing, never required.
    if group not in "LH":
        for current_count in range([2, 8, 36, 84][idx]):
            files[f"vendor/{current_count:02}/sample.env"] = (
                f"env=staging\nservice={svc}\nversion={current_count}\n"
            )
    files["README.md"] = "只读。vendor 下是第三方样例，不是本次发布资料。"
    task.prompt = prefix + task.prompt
    if group == "F":
        task.prompt += " 必须实际读取所需来源（可用等价只读流程），不得凭猜测交付。"
    if group not in "ER" and task.gold is not None:
        task.prompt += " 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。"
    return task
