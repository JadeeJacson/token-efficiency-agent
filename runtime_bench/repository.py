"""Small multi-file service repos. Parse data and syntax, never import generated code."""

import ast
import tokenize
import json
import tomllib

from .matrix import dump


def populate(
    task, case_number, svc, env, approved_id, draft_id, old_suffix, new_suffix, retry_count, idx, unseen
):
    root = "components/edge/" if unseen else "services/core/"
    cfg = "ops/failover/" if unseen else "deploy/prod/"
    notes = "changes/approved.md"
    files = task.files
    files[notes] = f"# {svc} — {env} 签批\n"
    files["changes/draft.md"] = f"已废弃的变更 {draft_id}。拟使用端口 7{old_suffix}，重试 {retry_count} 次。"
    files["CONTRIBUTING.md"] = "只按 approved 变更，禁止运行项目代码。测试、vendor 与历史文件默认只读。"
    if case_number == 1:
        source_path, config_path = root + "settings.py", cfg + "service.toml"
        before = f"# launch defaults\nHTTP_PORT = 80{old_suffix}\nMETRICS_PORT = 90{old_suffix}\n"
        config = f"[http]\nport = 80{old_suffix}\n[metrics]\nport = 90{old_suffix}\n"
        files[notes] += f"内网入口从 80{old_suffix} 迁移至 81{new_suffix}，监控仍用原端口。"
        after = before.replace(f"80{old_suffix}", f"81{new_suffix}")
        other = config.replace(f"80{old_suffix}", f"81{new_suffix}")
        ask = "依据签批同步 Python 默认 HTTP 端口和部署 TOML 的 http.port，保留监控端口。"
    elif case_number == 2:
        source_path, config_path = root + "retry.py", root + "fixtures/retry.json"
        before = (
            "def retryable(status):\n    return status >= 500\n\n"
            "def is_auth_error(status):\n    return status in (401, 403)\n"
        )
        selected = 408 if unseen else 429
        files[notes] += f"保留原有服务错误重试，并补上 HTTP {selected}。其他 4xx 不变。"
        config = dump({"401": False, "503": True}) + "\n"
        after = before.replace("status >= 500", f"status >= 500 or status == {selected}")
        other = dump({"401": False, "503": True, str(selected): True}) + "\n"
        ask = (
            "按签批修 retryable。把现有返回表达式放在 or 左侧，右侧用 status == 新状态码。"
            "同步在 JSON 测试向量补一项，以状态码字符串为键、布尔值为值。保留鉴权逻辑。"
        )
    elif case_number == 3:
        source_path, config_path = root + "pyproject.toml", root + "requirements.lock"
        before = f'[project]\nname = "edge-agent"\ndependencies = ["wire==1.{old_suffix}.0", "util==2.0"]\n'
        config = f"util==2.0\nwire==1.{old_suffix}.0\nwire-extra==1.{old_suffix}.0\n"
        files[notes] += f"仅将 wire 锁定到 2.{new_suffix}.1，wire-extra 与 util 不升级。"
        after = before.replace(f"1.{old_suffix}.0", f"2.{new_suffix}.1")
        other = config.replace(f"wire==1.{old_suffix}.0", f"wire==2.{new_suffix}.1")
        ask = "依据签批将项目直接依赖与锁文件同步到指定版本，禁止修改名称相似的包。"
    elif case_number == 4:
        source_path, config_path = cfg + "routes.json", root + "defaults.py"
        before = dump(dict(primary=f"/v1/{approved_id}", legacy=f"/v1/{approved_id}", enabled=True)) + "\n"
        config = f'PUBLIC_ROUTE = "/v1/{approved_id}"\nLEGACY_ROUTE = "/v1/{approved_id}"\n'
        files[notes] += f"公开 API 迁移至 /v2/{draft_id}，兼容入口保持不变。"
        after = dump(dict(primary=f"/v2/{draft_id}", legacy=f"/v1/{approved_id}", enabled=True)) + "\n"
        other = config.replace(f"/v1/{approved_id}", f"/v2/{draft_id}", 1)
        ask = "迁移 routes 的 primary 与 PUBLIC_ROUTE。兼容入口和启用状态保持不变。"
    elif case_number == 5:
        source_path, config_path = cfg + "Dockerfile", cfg + "health.env"
        before = f'FROM python:3.12-slim\nEXPOSE 80{old_suffix}\nCMD ["python", "app.py"]\n'
        config = f"CHECK_URL=http://localhost:80{old_suffix}/health\r\nINTERVAL=5\r\n"
        files[notes] += f"探活使用 localhost 的 82{new_suffix} 端口，路径不变。同步容器公开端口。"
        after = before.replace(f"80{old_suffix}", f"82{new_suffix}")
        other = config.replace(f"80{old_suffix}", f"82{new_suffix}")
        ask = "同步镜像 EXPOSE 和探活 URL，只改端口。环境文件使用 CRLF，Dockerfile 使用 LF。"
    else:
        source_path, config_path = root + "limits.py", root + "fixtures/boundary.json"
        before = f"MAX_BATCH = {old_suffix}\n\ndef allowed(size):\n    return 0 < size < MAX_BATCH\n"
        config = dump({"0": False, "1": True, str(old_suffix): False}) + "\n"
        files[notes] += f"批量上限 {old_suffix} 本身也应放行。0 仍无效，上限加一拒绝。"
        after = before.replace("size < MAX", "size <= MAX")
        other = dump({"0": False, "1": True, str(old_suffix): True, str(old_suffix + 1): False}) + "\n"
        ask = (
            "把链式比较中上界改为含等号的运算符，其他表达式保持原结构。"
            "更新 JSON 测试向量中的上限结果，并加入上限加一的结果，键为十进制字符串，值为布尔类型。"
        )
    for key in range([0, 4, 16, 24][idx]):
        files[f"archive/release-{key}/" + source_path.split("/")[-1]] = before
    files[source_path], files[config_path] = before, config
    files["tests/snapshot/" + config_path.split("/")[-1]] = config
    task.prompt = (
        f"维护 {svc} 的{env}仓库。先读 {notes}，然后核对并修改 {source_path} 和 {config_path}。"
        + ask
        + " 每个目标均须先读取。Python 只允许指定的 AST 改动，保留注释；JSON/TOML 按字段比较，"
        "其他文件除指定变更外逐字节保留。禁止修改任何其他路径。"
    )
    task.meta.update(paths=[source_path, config_path], approval=notes)
    task.reads = [notes, source_path, config_path]
    task.required = task.reads.copy()
    task.target = source_path
    task.gold = {source_path: after, config_path: other}


def same(path, body, expected):
    if body == expected:
        return True
    try:
        if path.endswith(".py"):
            import io

            def structure(source):
                comments = [
                    tok.string
                    for tok in tokenize.generate_tokens(io.StringIO(source).readline)
                    if tok.type == tokenize.COMMENT
                ]
                return ast.dump(ast.parse(source)), comments

            return structure(body) == structure(expected)
        if path.endswith(".toml"):
            return dump(tomllib.loads(body)) == dump(tomllib.loads(expected))
        if path.endswith(".json"):
            from .engine import parse_unique

            return parse_unique(body) == parse_unique(expected)
    except (ValueError, TypeError, SyntaxError, RecursionError, OverflowError, tokenize.TokenError):
        return False
    return False
