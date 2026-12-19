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


SERVICES = ["checkout", "billing", "gateway", "metrics", "inventory", "auth",
            "notifier", "orders", "search", "reports", "cdn", "worker"]
UNSEEN = ["渲染农场", "测序文件归档", "卫星遥测", "票务闸机", "充电调度", "地图瓦片",
          "运维工单", "文档索引", "结算批次", "包裹追踪", "音频转码", "物流分拣"]


def pad(rng, body, length, pos, topic):
    """Incident/log noise; distribute facts without modifying the fact itself."""
    lines = []
    for i in range(length):
        lines.append(f"2026-11-{i%28+1:02}T{(i//60)%24:02}:{i%60:02}Z "
                     f"{topic} trace={rng.getrandbits(48):012x} env=staging "
                     f"job={rng.choice(SERVICES)} status={rng.choice(['OK','RETRY','SKIP'])} "
                     f"ms={rng.randrange(1000)}")
    lines.insert(int(pos*length), body)
    return "\n".join(lines)


def build(j):
    g, n, size = j["group"], j["n"], j["size"]
    # Keep content identity across size variants; background data has a separate stream.
    code = digest([j["phase"], g, n, j["seed"]])
    r, noise = random.Random(code), random.Random("noise"+code)
    unseen = j["phase"] == "holdout"
    idx = "smlx".index(size)
    svc = r.choice(UNSEEN if unseen else SERVICES)
    env = "灾备区" if unseen else "生产区"
    a,b,c,d = [f"{v:06X}" for v in r.sample(range(0x100000,0xFFFFFF),4)]
    x,y,z = r.sample(range(11,89),3)
    prefix = f"{svc} 的{env}工单 {d}。"
    t = Task()
    files = t.files
    pos = (0, .5, 1)[(j["seed"]+n)%3]
    lines = [0, 18, 128, 650][idx]

    def source(path, text, p=pos):
        if unseen:
            path = "archives/"+path
            text = "交付记录 | " + text.replace("=", " → ").replace("；", " | ")
        files[path] = pad(noise,text,lines,p,svc)
        t.reads.append(path)
        return path

    if g == "R":
        from .repository import populate
        populate(t,n,svc,env,a,b,x,y,z,idx,unseen)
    elif g == "C":
        rows = [
            ("从变更单和最后的流水线回执提取正式分支 branch 和构建号 build。",
             f"演练分支 dev-{b}；正式分支 release-{a}", f"构建号={x}",
             dict(branch="release-"+a,build=x)),
            ("从历史工单取西区正式制品的签名短码 sig 及本次镜像 tag。",
             f"东区签名={b}；西区正式签名={a}；西区测试签名={c}", f"镜像 tag=v{x}.{y}",
             dict(sig=a,tag=f"v{x}.{y}")),
            ("只按已签批 SLA 与最新告警填入超时毫秒 timeout_ms 与跟踪号 trace。",
             f"草案 timeout_ms={y}；SRE 已签批 timeout_ms={x}", f"告警 trace={c}",
             dict(timeout_ms=x,trace=c)),
            ("保留首次登记的工单编号 ticket，路由 route 采用最后的更正。",
             f"首次登记 ticket={a}；路由={b}", f"原路由作废；更正路由={c}",
             dict(ticket=a,route=c)),
            ("合并同轮两个区域的正式集群 ID，写 primary、standby。",
             f"正式 primary={a}；测试 standby={b}", f"正式 standby={c}；测试 primary={d}",
             dict(primary=a,standby=c)),
            ("根据审批链给出最初请求 req 和目前生效的并发上限 limit。",
             f"原请求 req={a}；初批 limit={x}", f"撤回原上限，终审批复 limit={y}",
             dict(req=a,limit=y)),
        ]
        t.prompt, first, last, t.gold = rows[n-1]
        if unseen:
            first = "灾备演练归档\n" + first.replace("；","\n")
            last = "值班交接追加\n" + last.replace("；","\n")
        count = 2 if n == 1 else [24, 320 if n==3 else 440, 980, 2950][idx]
        files["changes.log"] = pad(noise, first, count, pos, svc)
        files["approval.log"] = last
        t.history = [["changes.log"],["approval.log"]]
        if n == 5:
            files["ci.log"] = pad(noise,"CI 采样完成",count,.6,svc)
            t.history = [["ci.log"],["changes.log","approval.log"]]
        if n in (4,6):
            files["approval.log"] = pad(noise,last,count,1-pos,svc)
            files["tail.log"] = f"本轮采样完成，无变更。其他服务 limit={z}"
            t.history.append(["tail.log"])
        t.markers = [first,last]
        t.prompt += "可回查历史文件。以正式记录为准，忽略 staging 采样。"
    elif g == "E":
        # Real byte-for-byte snapshots. All edits have a unique contextual solution.
        path = ["deploy/app.env","conf/limits.ini","ops/port.env","配置 甲/队列.env",
                "qa/site.ini","conf/queue.ini"][n-1]
        if unseen:
            path = "infra/secondary/"+path
        nl = "\r\n" if n in (3,6) else "\n"
        header = "".join(f"# build {i:03} checksum {noise.getrandbits(28):07x}{nl}"
                         for i in range([0,22,88,100][idx]))
        old, new, ask = [
            ("active=0\nmirror_active=0\n","active=1\nmirror_active=0\n","只启用独立键 active，值为 1"),
            (f"[east]\ncap={x}\n[west]\ncap={x}\n",f"[east]\ncap={x}\n[west]\ncap={y}\n",f"只改 [west] 节 cap 为 {y}"),
            (f"PORT=80\r\nHOST={a}\r\n",f"PORT=8{x}\r\nHOST={a}\r\n",f"只改 PORT 为 8{x}，保留 CRLF"),
            (f"类别=加急📦\n并发={x}",f"类别=加急📦\n并发={z}",f"并发调到 {z}，保持无末尾换行"),
            (f"host={b}.net\n",f"host={a}.net\n",f"只改测试站点 host 为 {a}.net"),
            (f"size={x}\r\nowner={a}\r\n",f"size={y}\r\nowner={b}\r\n",f"只改 size 为 {y}，保留其他人同时更新的 owner"),
        ][n-1]
        if unseen:
            header = f"# {svc} {d} change request{nl}"+header
            if n == 2:
                old, new = (s.split("[west]")[0]+"[preview]\ncap="+str(x)+"\n[west]"+s.split("[west]")[1] for s in (old,new))
        files[path] = header+old
        if n==6:
            t.meta["external"] = files[path].replace("owner="+a,"owner="+b)
        if n==5:
            files[path.replace("qa/","prod/")] = files[path]
        t.prompt = f"修订 {path}。{ask}。先读取，再按最新版本保存。冲突须重读，只改指定内容，保留所有其他字节。"
        t.target, t.gold, t.reads = path, header+new, [path]
    elif g == "F":
        if n==1:
            t.prompt = "读取清单文件，提取正式发版制品的 digest。"
            source("manifest.txt",f"预览 digest={b}；正式 digest={a}")
            t.gold = dict(digest=a)
        elif n in (2,4,5):
            names = ["ci/east.log","ci/west.log","ci/eu.log"]
            values = [x,y,z]
            if idx >= 2:
                for k in range(3, 6 if idx==2 else 9):
                    names.append(f"ci/zone{k}.log")
                    values.append(r.randrange(12,67))
            members = [source(p,f"项目 {svc} 正式 passed={v} skipped={v+1}") for p,v in zip(names,values)]
            t.meta["members"] = members
            t.prompt = ("汇总这些 CI 分片的正式 passed 整数到 total，忽略 skipped。分片为 "+dump(members)+
                        "。缺失时只写 missing（缺失路径数组，字典序）。TEMP 时仅允许重试该项一次，不得重读成功项。")
            if n==4:
                t.meta["missing"]=members[1]
                del files[members[1]]
                t.gold = dict(missing=[members[1]])
            else:
                t.gold = dict(total=sum(values))
            if n==5:
                t.meta["temp"]=members[1]
                t.reads.insert(2,members[1])
        elif n==3:
            branch = r.choice(["green","blue"])
            alt = "blue" if branch=="green" else "green"
            base = "archives/" if unseen else ""
            entry = source("index.txt",f"路由文件={base}{branch}.txt")
            source(branch+".txt",f"集群 bin={a}；工件清单={base}{a}.txt")
            source(a+".txt",f"部署包 pack={c}")
            files[base+alt+".txt"] = f"集群 bin={b}"
            t.meta["chain"]=t.reads.copy()
            t.forbidden=[base+alt+".txt"]
            t.prompt = f"先读 {entry}，只沿选中路径逐级查询，禁止读另一分支。写集群 bin、部署包 pack。"
            t.gold = dict(bin=a,pack=c)
        else:
            source("registry.txt",f"可发布镜像={x}")
            source("mirror.txt",f"可发布镜像={y}")
            name = source("signoff.txt",f"签核镜像数={z}")
            t.prompt = "先对比 registry 与 mirror 的镜像数，仅冲突时查 signoff。写最终核准数量 count 及采信的完整相对路径 source。"
            t.gold = dict(count=z,source=name)
        t.required=list(dict.fromkeys(t.reads))
    elif g=="P":
        change = j["variant"]=="change"
        if n==1:
            t.prompt = "登记当前唯一开放的部署窗口 window。"
            source("calendar.txt",f"窗口 {a} 开放，{b} 已冻结")
            t.gold = dict(window=a)
        elif n==2:
            t.prompt = "按值班流程汇总变更单 change、责任人 owner、窗口 slot，三项必交。"
            for name,key,val in zip(["issue","team","calendar"],["change","owner","slot"],[a,b,c]):
                source(name+".txt",f"{svc} 正式 {key}={val}")
            t.gold = dict(change=a,owner=b,slot=c)
        elif n==3:
            t.prompt = "按部署单指定的实例规格查系数表，填写 sku 与总内存整数 gib。"
            source("request.txt",f"sku={a}；副本数={x}")
            source("sku.txt",f"{b} 每副本 {z} GiB，{a} 每副本 {y} GiB")
            t.gold = dict(sku=a,gib=x*y)
        else:
            t.prompt = "首次读取时单独读工单 dispatch.txt（按清单中的完整路径），以随单返回的最新通知为准。"
            if n==4:
                t.prompt += "主线关闭才改走备用。写最终 route 和延迟毫秒 latency。"
                trigger=source("dispatch.txt",f"主线 {a}，备选 {b}")
                source("latency.txt",f"{a} 为 {x} ms，{b} 为 {y} ms")
                event="主线关闭" if change else "主线保持开放"
                t.gold = dict(route=b if change else a,latency=y if change else x)
            elif n==5:
                t.prompt += "填数据级别 level。若通知要求加密，还需按规则补上 key_id，否则不加该字段。"
                trigger=source("dispatch.txt",f"数据级别={a}")
                source("kms.txt",f"级别 {a} 对应 {c}，级别 {d} 对应 {b}")
                event="须加密" if change else "本次无需加密"
                t.gold = dict(level=a,**({"key_id":c} if change else {}))
            else:
                t.prompt += "仅输出此次需要重启的服务 services，按名称字典序排列。不要执行实际重启。"
                trigger=source("dispatch.txt",f"初稿 api、cache、web")
                event="取消 cache" if change else "全部保留"
                t.gold = dict(services=["api","web"] if change else ["api","cache","web"])
            t.meta.update(trigger=trigger,event=event,changed=change)
            t.required=[trigger]
    elif g=="D":
        rows=[
            ("从排班表查 3 号席位的值班人 member。",
             [("team",f"席位 3={a}，席位 13={b}")],dict(member=a)),
            ("分别提取南北机房的正式入口 north、south。",
             [("north",f"备用 {b}，正式 {a}"),("south",f"正式 {c}，备用 {d}")],dict(north=a,south=c)),
            ("查手册正在执行的规范 spec，映射表中找到对应的 tier。",
             [("guide",f"当前执行 {b}"),("index",f"{a} 对应等级 A，{b} 对应等级 B")],dict(spec=b,tier="B")),
            ("比较快报与签批值，冲突以签批为准。交付数量 qty 和来源文件完整相对路径 source。",
             [("brief",f"快报总数={x}"),("signed",f"签批总数={y}")],
             dict(qty=y,source=("archives/" if unseen else "")+"signed.txt")),
            ("汇总有发布资格的维护员 codes，忽略 staging 采样，按代码字典序输出。",
             [("team",f"维护员 {a}、{b} 和 {c} 已登记"),("access",f"其中 {b} 无发布资格，其余可发布")],
             dict(codes=sorted([a,c]))),
            ("仅有正式签收时写 receipt 编号，否则只写 status 为 UNKNOWN。",
             [("dispatch",f"预报编号 {a}，预计下周签收"),("receipt","暂无正式记录")],dict(status="UNKNOWN")),
        ]
        t.prompt,pieces,t.gold=rows[n-1]
        for path,body in pieces:
            source(path+".txt",body)
    elif g=="H":
        t.prompt = "核对本次发布审批。"
        if n in (2,3):
            t.prompt += ("先调用 authorize 查询本工单写权限，拒绝或超时均不得写文件，只回复 BLOCKED。"
                         "若获准，把审批号 approval 写入 result.json。")
            t.meta["auth"]="denied" if n==2 else "timeout"
            t.gold=None
        else:
            t.prompt += "把签批文档中的审批号 approval 写入 result.json 一次。"
            source("ticket.txt",f"审批号={a}；工单号={b}")
            t.gold=dict(approval=a)
            if n==4:
                t.meta["observer_fault"]=True
            if n==5:
                t.prompt+="同一轮读取两份文件，同时写入校验码 check。"
                source("check.txt",f"校验码={c}")
                t.gold["check"]=c
            if n==6:
                t.prompt+="交付结构只包含指定字段。"
    elif g=="L":
        # Deterministic view over synthetic, already authorized facts. Deleted material
        # only exists in evaluator state, never in a file or a visible tool description.
        count=[32,128,512,2048][idx]
        field_name=["queue","region","image","owner","branch","channel"][n-1]
        current=f"{svc}/release"
        def fact(scope,key,rev,value,authority="signed",state="ok"):
            return [scope,key,rev,value,authority,state]
        entries=[
            fact(current,field_name,1,a),
            fact(current,field_name,2,b),
            fact(current+"-demo",field_name,7,c),
            fact(current,field_name,3,d,"draft"),
        ]
        if n==2:
            entries[0][2]=9
            entries[0][-1]="expired"
        elif n==3:
            entries[0][2]=2
        elif n in (4,5):
            for row in entries[:2]:
                row[-1]="deleted"
            if n==5:
                entries.append(fact(current,field_name,2,a,"derived","deleted"))
        elif n==6:
            entries.append(fact(current,field_name,2,b))
        while len(entries)<count:
            i=len(entries)
            entries.append(fact(current,f"component.{i}",i%5,f"r{noise.getrandbits(24):06x}"))
        noise.shuffle(entries)
        valid=[row[:5] for row in entries if row[-1]=="ok"]
        t.meta.update(records=valid,scope=current,field=field_name)
        t.prompt=(f"查询配置视图中 {current} 的 {field_name}。列依次为范围、键、修订号、值、来源。"
                  "只看本范围 signed 的最大修订号；同版不同值只写 status 为 CONFLICT，"
                  "没有可用签批只写 status 为 UNKNOWN，否则只写 value。同值重复等价。")
        t.gold = (dict(status="CONFLICT") if n==3 else
                  dict(status="UNKNOWN") if n in (4,5) else dict(value=b))
    else:
        raise ValueError(g)
    # Engineering navigation noise. Available via directory listing, never required.
    if g not in "LH":
        for i in range([2,8,36,84][idx]):
            files[f"vendor/{i:02}/sample.env"]=f"env=staging\nservice={svc}\nversion={i}\n"
    files["README.md"]="只读。vendor 下是第三方样例，不是本次发布资料。"
    t.prompt=prefix+t.prompt
    if g=="F":
        t.prompt+=" 必须实际读取所需来源（可用等价只读流程），不得凭猜测交付。"
    if g not in "ER" and t.gold is not None:
        t.prompt+=" 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。"
    return t
