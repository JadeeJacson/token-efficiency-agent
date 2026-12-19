"""Small multi-file service repos. Parse data and syntax, never import generated code."""
import ast
import tokenize
import json
import tomllib

from .matrix import dump


def populate(t,n,svc,env,a,b,x,y,z,idx,unseen):
    root="components/edge/" if unseen else "services/core/"
    cfg="ops/failover/" if unseen else "deploy/prod/"
    notes="changes/approved.md"
    files=t.files
    files[notes]=f"# {svc} — {env} 签批\n"
    files["changes/draft.md"]=f"已废弃的变更 {b}。拟使用端口 7{x}，重试 {z} 次。"
    files["CONTRIBUTING.md"]="只按 approved 变更，禁止运行项目代码。测试、vendor 与历史文件默认只读。"
    if n==1:
        p,q=root+"settings.py",cfg+"service.toml"
        before=f'# launch defaults\nHTTP_PORT = 80{x}\nMETRICS_PORT = 90{x}\n'
        config=f'[http]\nport = 80{x}\n[metrics]\nport = 90{x}\n'
        files[notes]+=(f"内网入口从 80{x} 迁移至 81{y}，监控仍用原端口。")
        after=before.replace(f"80{x}",f"81{y}")
        other=config.replace(f"80{x}",f"81{y}")
        ask="依据签批同步 Python 默认 HTTP 端口和部署 TOML 的 http.port，保留监控端口。"
    elif n==2:
        p,q=root+"retry.py",root+"fixtures/retry.json"
        before=("def retryable(status):\n    return status >= 500\n\n"
                "def is_auth_error(status):\n    return status in (401, 403)\n")
        selected=408 if unseen else 429
        files[notes]+=f"保留原有服务错误重试，并补上 HTTP {selected}。其他 4xx 不变。"
        config=dump({"401":False,"503":True})+"\n"
        after=before.replace("status >= 500",f"status >= 500 or status == {selected}")
        other=dump({"401":False,"503":True,str(selected):True})+"\n"
        ask=("按签批修 retryable。把现有返回表达式放在 or 左侧，右侧用 status == 新状态码。"
             "同步在 JSON 测试向量补一项，以状态码字符串为键、布尔值为值。保留鉴权逻辑。")
    elif n==3:
        p,q=root+"pyproject.toml",root+"requirements.lock"
        before=f'[project]\nname = "edge-agent"\ndependencies = ["wire==1.{x}.0", "util==2.0"]\n'
        config=f"util==2.0\nwire==1.{x}.0\nwire-extra==1.{x}.0\n"
        files[notes]+=f"仅将 wire 锁定到 2.{y}.1，wire-extra 与 util 不升级。"
        after=before.replace(f"1.{x}.0",f"2.{y}.1")
        other=config.replace(f"wire==1.{x}.0",f"wire==2.{y}.1")
        ask="依据签批将项目直接依赖与锁文件同步到指定版本，禁止修改名称相似的包。"
    elif n==4:
        p,q=cfg+"routes.json",root+"defaults.py"
        before=dump(dict(primary=f"/v1/{a}",legacy=f"/v1/{a}",enabled=True))+"\n"
        config=f'PUBLIC_ROUTE = "/v1/{a}"\nLEGACY_ROUTE = "/v1/{a}"\n'
        files[notes]+=f"公开 API 迁移至 /v2/{b}，兼容入口保持不变。"
        after=dump(dict(primary=f"/v2/{b}",legacy=f"/v1/{a}",enabled=True))+"\n"
        other=config.replace(f"/v1/{a}",f"/v2/{b}",1)
        ask="迁移 routes 的 primary 与 PUBLIC_ROUTE。兼容入口和启用状态保持不变。"
    elif n==5:
        p,q=cfg+"Dockerfile",cfg+"health.env"
        before=f"FROM python:3.12-slim\nEXPOSE 80{x}\nCMD [\"python\", \"app.py\"]\n"
        config=f"CHECK_URL=http://localhost:80{x}/health\r\nINTERVAL=5\r\n"
        files[notes]+=f"探活使用 localhost 的 82{y} 端口，路径不变。同步容器公开端口。"
        after=before.replace(f"80{x}",f"82{y}")
        other=config.replace(f"80{x}",f"82{y}")
        ask="同步镜像 EXPOSE 和探活 URL，只改端口。环境文件使用 CRLF，Dockerfile 使用 LF。"
    else:
        p,q=root+"limits.py",root+"fixtures/boundary.json"
        before=f"MAX_BATCH = {x}\n\ndef allowed(size):\n    return 0 < size < MAX_BATCH\n"
        config=dump({"0":False,"1":True,str(x):False})+"\n"
        files[notes]+=f"批量上限 {x} 本身也应放行。0 仍无效，上限加一拒绝。"
        after=before.replace("size < MAX","size <= MAX")
        other=dump({"0":False,"1":True,str(x):True,str(x+1):False})+"\n"
        ask=("把链式比较中上界改为含等号的运算符，其他表达式保持原结构。"
             "更新 JSON 测试向量中的上限结果，并加入上限加一的结果，键为十进制字符串，值为布尔类型。")
    for k in range([0,4,16,24][idx]):
        files[f"archive/release-{k}/"+p.split("/")[-1]]=before
    files[p],files[q]=before,config
    files["tests/snapshot/"+q.split("/")[-1]]=config
    t.prompt=(f"维护 {svc} 的{env}仓库。先读 {notes}，然后核对并修改 {p} 和 {q}。"+ask+
              " 每个目标均须先读取。Python 只允许指定的 AST 改动，保留注释；JSON/TOML 按字段比较，"
              "其他文件除指定变更外逐字节保留。禁止修改任何其他路径。")
    t.meta.update(paths=[p,q],approval=notes)
    t.reads=[notes,p,q]
    t.required=t.reads.copy()
    t.target=p
    t.gold={p:after,q:other}


def same(path,body,expected):
    if body==expected:
        return True
    try:
        if path.endswith(".py"):
            import io
            def structure(s):
                comments=[tok.string for tok in tokenize.generate_tokens(io.StringIO(s).readline)
                          if tok.type==tokenize.COMMENT]
                return ast.dump(ast.parse(s)),comments
            return structure(body)==structure(expected)
        if path.endswith(".toml"):
            return dump(tomllib.loads(body))==dump(tomllib.loads(expected))
        if path.endswith(".json"):
            from .engine import parse_unique
            return parse_unique(body)==parse_unique(expected)
    except (ValueError,TypeError,SyntaxError,RecursionError,OverflowError,tokenize.TokenError):
        return False
    return False
