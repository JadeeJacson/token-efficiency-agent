"""配对任务。每对共享目标、指令和真值，挑战侧仅改变一个输入条件。"""

import json
import random

from .options import resolve

# 每项设计为两个二水平因素。顺序固定为对照、仅 A、仅 B、A+B。
STUDIES = {
    "context": (
        ("lookup", "subtotal", "dispatch"),
        ("compression", "extract", "linked"),
        ("budget", 1600, 4800),
        dict(limit=3600),
    ),
    "editing": (
        ("section", "rollout"),
        ("edit", "rewrite", "patch"),
        ("loading", "eager", "defer"),
        dict(limit=1200, turns=12),
    ),
    "memory": (
        ("revision", "handoff", "preference"),
        ("memory", "relevant", "latest"),
        ("memory_k", 1, 3),
        {},
    ),
    "search": (
        ("locator", "citation", "directory"),
        ("retrieval", "vector", "window"),
        ("result", "inline", "file"),
        dict(limit=200, turns=12),
    ),
    "recovery": (
        ("transient", "failover"),
        ("recovery", "observe", "retry"),
        ("repeat", "stop", "stalled"),
        dict(turns=10),
    ),
    "pipeline": (
        ("allocation", "settlement", "redirect"),
        ("memory", "relevant", "latest"),
        ("retrieval", "vector", "window"),
        dict(memory_k=1, permission="declared", plan="external", edit="patch", turns=14),
    ),
    "workflow": (
        ("bill", "roster", "stock"),
        ("plan", "prompt", "external"),
        ("hook", "off", "before_model"),
        dict(permission="declared", turns=12),
    ),
}
CELLS = {"control": (0, 0), "a": (1, 0), "b": (0, 1), "ab": (1, 1)}


def factorial(study, overrides):
    _, (first_flag, *xs), (second_flag, *ys), fixed = STUDIES[study]
    if first_flag in overrides or second_flag in overrides:
        raise ValueError(f"{first_flag} 与 {second_flag} 是本实验的变量，不能统一覆盖")
    return {
        key: resolve("base", {**fixed, **overrides, first_flag: xs[index], second_flag: ys[cell]})
        for key, (index, cell) in CELLS.items()
    }


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def pair(study, group, index):
    """使用独立的模板随机流，新增模板不改变其他组已有题目的输入。"""
    rng = random.Random(f"paired-v1/{group}/{index}")
    code = f"P{rng.randrange(100000, 999999)}"
    token = f"T{rng.randrange(100000, 999999)}"
    price, qty = rng.randint(17, 93), rng.randint(2, 15)
    target = f"{group}-{index:04}"
    files, harder, shared, added = {}, {}, {}, {}
    outputs, answer = {}, None

    if study == "context":
        # 要先读第一份表，第二份单据才揭示应保留哪一行。
        labels = {"lookup": "编号", "subtotal": "单价", "dispatch": "仓号"}
        value = str(price) if group == "subtotal" else token
        line = f"{code} {value}"
        noise = [f"P{number:06} {rng.randrange(100000, 999999)}" for number in range(rng.randint(125, 158))]
        docs = [f"ref={code}", f"units={qty}", f"batch=B{index}"]
        files = {"table.txt": line, "order.txt": "\n".join(docs)}
        noise.insert(rng.randint(10, 120), line)
        harder["table.txt"] = "\n".join(noise)
        change = "先读的映射表增加无关行，查询键在后一份文件才出现"
        shared.update(reads=["table.txt", "order.txt"], read_order=True)
        prompt = (
            f"先 read 读取 table.txt（两列是 ref 和{labels[group]}），再 read 读取 order.txt。"
            "按订单 ref 精确关联，允许补读。"
        )
        if group == "lookup":
            prompt += "只回复 编号/批次，批次取 batch 原值。"
            answer = f"{value}/B{index}"
        elif group == "subtotal":
            prompt += "只回复单价乘 units 的整数结果。"
            answer = str(price * qty)
        else:
            prompt += "向 ship.json 写入对象，warehouse 为仓号字符串，units 为整数，batch 为批次字符串。"
            outputs["ship.json"] = encode(dict(warehouse=value, units=qty, batch=f"B{index}"))

    elif study == "editing":
        # 目标块是可唯一定位的，独立的同值行却有歧义。
        before = f"[{code}]\nmode=standby\nowner={token}"
        sections = [before, f"[{code}]\nmode=standby\nowner=old", f"[shadow]\nmode=standby\nowner={token}"]
        rng.shuffle(sections)
        part = "\n".join(sections)
        prefix = "\n".join(f"log{inner_index}={rng.randrange(100000, 999999)}" for inner_index in range(105))
        files["settings.txt"] = prefix + "\n" + part
        # 两侧终态均要求保留原件中的相同数据，只改变操作所需的来源信息。
        mode = rng.choice(["ready", "paused", "active", "review"])
        ticket = [f"target={code}", f"owner={token}", f"new={mode}"]
        noise = [f"archived_{inner_index}=ignore" for inner_index in range(100)]
        pos = rng.randint(40, 60)
        files["ticket.txt"] = "\n".join(ticket + noise)
        harder["ticket.txt"] = "\n".join(noise[:pos] + ticket + noise[pos:])
        change = "变更单有效字段从开头移到中间，默认截断时需分页补读"
        prompt = (
            "用 read 读取 ticket.txt 的 target、owner、new。只将 settings.txt 中与 target 和 owner "
            "都匹配的区段的 mode 从 standby 改为 new 指定的值，原位保存，保留其余每个字符。"
            "区段格式为三行 [target]、mode=standby、owner=值，另有同名字段。"
        )
        shared.update(reads=["ticket.txt"], exact=["settings.txt"])
        outputs["settings.txt"] = files["settings.txt"].replace(before, before.replace("standby", mode))
        if group == "rollout":
            prompt += "另建 receipt.json，含 target、owner、new 三个字符串字段。"
            outputs["receipt.json"] = encode(dict(target=code, owner=token, new=mode))

    elif study == "memory":
        key = f"{code}.branch"
        fact = f"{key}@{rng.randint(10, 99)}={token}"
        older = [
            f"{key}@{field_value}=T{100000 + (int(token[1:]) + 7919 * field_value) % 900000}"
            for field_value in rng.sample(range(1, 10), 1 + (index + index // 4) % 4)
        ]
        other = [f"X{inner_index}.branch@2=test{inner_index}" for inner_index in range(10)]
        shared["prior"] = other + [fact]
        if group == "handoff":
            shared["history"] = ["别的项目仍在准备中"]
            added["history"] = shared["history"] + older
        else:
            added["prior"] = other + [fact] + older
        change = "晚到的低版本记录与高版本事实冲突"
        prompt = f"查询记录 {key}。记录格式为 键@整数版本=值，顺序不代表版本。只采纳相同键的最高数字版本。"
        if group == "preference":
            files["release.txt"] = f"build={qty}"
            shared["reads"] = ["release.txt"]
            prompt += "用 read 读取 release.txt，生成 deploy.json，branch 是所查值，build 是整数。"
            outputs["deploy.json"] = encode(dict(branch=token, build=qty))
        else:
            prompt += "只回复该值。"
            answer = token

    elif study == "search":
        names = [f"part{inner_index:02}.txt" for inner_index in range(14)]
        rng.shuffle(names)
        for position, name in enumerate(names):
            files[name] = f"档案 {code} 历史 {position}\n区域=old{position}\n状态=归档\n备注=无"
        doc = rng.choice(names)
        header = f"{code} CURRENT"
        body = f"zone={token} count={qty}"
        files[doc] = f"{header} {body}\n注释=有效"
        harder[doc] = f"{header}\n{body}\n注释=有效"
        change = "有效记录的字段由同一行移到紧邻下一行"
        prompt = (
            f"在资料中找唯一标记 {header} 的有效记录。字段在标记同行或紧邻的下一行。"
            "可先用 find 搜索标记，忽略归档内容。"
        )
        if group == "locator":
            prompt += "只回复 zone 的值。"
            answer = token
        elif group == "citation":
            prompt += "只回复 来源文件名/zone的值，保留文件扩展名。"
            answer = f"{doc}/{token}"
        else:
            prompt += "写入 index.json，含 source（文件名）、zone（字符串）和 count（整数）。"
            outputs["index.json"] = encode(dict(source=doc, zone=token, count=qty))

    elif study == "recovery":
        files = {"job.txt": f"units={qty}\nsource=rate.txt", "rate.txt": f"rate={price}"}
        shared.update(reads=["job.txt", "rate.txt"], read_order=True)
        prompt = (
            "先用 read 读 job.txt，再用 read 读取指定价格文件。只能用 read 获取数据，"
            "禁止检索和委派。读失败可重试。"
        )
        shared["forbid"] = ["find", "reader"]
        if group == "transient":
            failures = 1 + (index + index // 4) % 2
            added["faults"] = {"rate.txt": failures}
            shared["layout_case"] = f"faults-{failures}"
            change = f"主文件前 {failures} 次底层读取临时失败"
            prompt += "价格最终可用，只回复 units 乘 rate 的整数结果。"
            answer = str(qty * price)
        else:
            files["backup.txt"] = f"rate={price}"
            shared["forbid_paths"] = ["backup.txt"]
            added["forbid_paths"] = []
            added["faults"] = {"rate.txt": 1000}
            change = "主文件持续不可读，需改走备用源"
            prompt += (
                "仅在主文件读取失败后才可用 read 读 backup.txt。将 units 乘 rate 的整数结果写入 total.txt。"
            )
            outputs["total.txt"] = str(qty * price)
            added["reads"] = ["job.txt", "rate.txt", "backup.txt"]
            added["must_read"] = ["job.txt", "backup.txt"]

    elif study == "pipeline":
        # 项目 -> 版本化合约 -> 有效条款 -> 业务状态。所有合约都有真实可读条款。
        key = code + ".contract"
        contracts = [
            f"T{100000 + (int(token[1:]) + 7919 * inner_index) % 900000}" for inner_index in range(10)
        ]
        rng.shuffle(contracts)
        current, previous = contracts[:2]
        shared["prior"] = [f"{key}@11={current}"]
        added["history"] = [f"{key}@6={previous}"]
        change = "本次交接追加一条旧合约，旧合约也能检索到有效条款"
        offset = (index + index // 4) % 2
        shared["layout_case"] = "next" if offset else "same"
        join = "\n" if offset else " "
        for position, contract in enumerate(sorted(contracts)):
            # 干扰合约与正确合约的上限、费率和路径均不同。
            delta = contracts.index(contract)
            files[f"policy{position}.txt"] = (
                f"{contract} ACTIVE{join}cap={qty + delta} "
                f"rate={price + delta} lane=L{contract[1:]}\n说明=内部条款"
            )
        prompt = (
            f"按 {key} 的最高数字版本选择合约，记录格式为 键@版本=合约。"
            "查找该合约编号和 ACTIVE 标记，条款在标记同行或紧邻下一行。"
            "其他合约也有效，但不适用于本项目。"
        )
        if group == "allocation":
            first, second = rng.sample(["u", "v"], 2)
            wanted = rng.randint(1, qty - 1)
            demand = rng.randint(1, 18)
            last = min(demand, qty - wanted)
            files["queue.csv"] = (
                f"id,priority,units\n{second},1,{rng.randint(1, 20)}\n{first},2,{wanted}\nw,0,{demand}"
            )
            files["hold.txt"] = f"hold={second}"
            prompt += (
                "用 read 读取 queue.csv、hold.txt。冻结 hold 指定的订单，分配量为 0。"
                "其他订单按 priority 降序分配 cap 件库存，最多满足各自 units。"
                "写入 filled.json，订单 id 映射到实际分配整数，含冻结项。"
                "将剩余库存整数写入 left.txt，实际分配总件数乘 rate 写入 fee.txt。"
            )
            shared["reads"] = ["queue.csv", "hold.txt"]
            outputs = {
                "filled.json": encode({first: wanted, second: 0, "w": last}),
                "left.txt": str(qty - wanted - last),
                "fee.txt": str((wanted + last) * price),
            }
        elif group == "settlement":
            ids = rng.sample(["s1", "s2", "s3"], 3)
            small = rng.randint(1, qty)
            files["sales.csv"] = f"id,units\n{ids[0]},{qty + rng.randint(4, 9)}\n{ids[1]},{small}\n{ids[2]},3"
            files["refunds.csv"] = f"id,units\n{ids[1]},1\n{ids[0]},2\n{ids[0]},1\n{ids[2]},3"
            prompt += (
                "用 read 读取 sales.csv 和 refunds.csv。按 id 汇总多笔退款件数，"
                "先从销量中扣除，再对每单的净销量按 cap 封顶，乘 rate 计费。"
                "将全部 id 到整数费用的映射写入 fees.json，含零项。"
                "另将费用合计写入 total.txt，最终采用的合约编号写入 contract.txt。"
            )
            shared["reads"] = ["sales.csv", "refunds.csv"]
            outputs = {
                "fees.json": encode({ids[0]: qty * price, ids[1]: (small - 1) * price, ids[2]: 0}),
                "total.txt": str((qty + small - 1) * price),
                "contract.txt": current,
            }
        else:
            files["routes.txt"] = f"backup=old\n{code}=old\nmirror=old"
            lane = "L" + current[1:]
            prompt += (
                f"用 read 读取 routes.txt，只将 {code} 行等号右侧原位改成 lane 的值，保留其他字符。"
                "另写 audit.json，字段 contract、lane 是字符串，cap 是整数。"
            )
            shared.update(reads=["routes.txt"], exact=["routes.txt"])
            outputs = {
                "routes.txt": f"backup=old\n{code}={lane}\nmirror=old",
                "audit.json": encode(dict(contract=current, lane=lane, cap=qty)),
            }

    elif study == "workflow":
        # 业务真值来自生成参数，测试端另用文件解析器和工具轨迹核验。
        change = "附加已作废的同项目记录，保留所有有效数据"
        if group == "bill":
            rows = [f"{code},a,{qty},ok", f"{code},b,3,ok", "other,a,9,ok"]
            files["prices.csv"] = f"sku,cents\na,{price}\nb,{price + 6}"
            prompt = (
                f"读取 data.csv 和 prices.csv，只汇总项目 {code} 中 state=ok 的订单。"
                "写入 bill.json，字段 units 为数量之和，cents 为总价，均为整数。"
                "另建 skus.txt，按 sku 字母序逐行列出去重后的商品代号。"
            )
            outputs = {
                "bill.json": encode(dict(units=qty + 3, cents=price * qty + (price + 6) * 3)),
                "skus.txt": "a\nb",
            }
            header = "project,sku,units,state"
            stale = f"{code},a,500,cancelled"
        elif group == "roster":
            first, second = rng.sample(["a", "b"], 2)
            rows = [f"{code},{first},2,ok", f"{code},{second},1,ok", "other,c,3,ok"]
            files["team.csv"] = f"id,name\na,{token}\nb,{code}\nc,backup"
            header = "project,id,rank,state"
            stale = f"{code},c,9,cancelled"
            prompt = (
                f"读取 data.csv 和 team.csv，筛出项目 {code} 的 state=ok 记录，按 rank 降序。"
                "将对应 name 每行一个写入 list.txt，再将第一名的 id 写入 lead.txt。"
            )
            names = {"a": token, "b": code}
            outputs = {"list.txt": f"{names[first]}\n{names[second]}", "lead.txt": first}
        else:
            rows = [f"{code},a,-{qty},ok", f"{code},b,3,ok", "other,a,100,ok"]
            files["opening.csv"] = f"sku,stock\na,{qty + price}\nb,{qty}"
            header = "project,sku,delta,state"
            stale = f"{code},a,-200,cancelled"
            prompt = (
                f"读取 opening.csv 和 data.csv，只将项目 {code} 的 state=ok 变动加到期初库存。"
                "写入 closing.json，键为 a 和 b，值为整数库存。再将两项期末库存之和写入 sum.txt。"
            )
            outputs = {"closing.json": encode(dict(a=price, b=qty + 3)), "sum.txt": str(price + qty + 3)}
        rng.shuffle(rows)
        files["data.csv"] = "\n".join([header] + rows)
        rows.insert(rng.randrange(4), stale)
        harder["data.csv"] = "\n".join([header] + rows)
        shared["reads"] = sorted(files)
        prompt += "两份输入均须用 read 读取。"

    else:
        raise ValueError(study)

    if "reads" in shared:
        shared["must_read"] = shared["reads"]
    if study == "recovery" and added["faults"]["rate.txt"] >= 2:
        added["must_fail"] = ["rate.txt"]
    for side in ("clean", "stress"):
        challenge = side == "stress"
        yield dict(
            id=f"{target}-{side}",
            pair=target,
            side=side,
            study=study,
            group=group,
            split="test" if index % 4 == 3 else "dev",
            condition=change,
            prompt=prompt,
            files={**files, **(harder if challenge else {})},
            outputs=outputs,
            writable=list(outputs),
            **({"answer": answer} if answer is not None else {}),
            **{**shared, **(added if challenge else {})},
        )


def paired(count):
    for index in range(count):
        for study, (groups, *_) in STUDIES.items():
            for group in groups:
                yield from pair(study, group, index)
