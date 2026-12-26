"""Candidate memory protocol for typed asset access and scoped exact retrieval."""

import json
import re
from time import perf_counter

from agent.session import Session
from evals.provenance import fingerprint
from evals.r62_r72_refine.memory import CATALOG, INJECT, Store, facts, script
from lab.memory_v3 import OVERRIDE, selective
from r6.probes import mini, tool
from r7.query import Guard, encode

ASSET_ARGS = {"source": "current"}


def select_initial(store, prompt, catalog, has_asset):
    if "授权归档" in prompt and "不要用现值替代" in prompt:
        return {}
    explicit = re.findall(r"(?:字段|设置键)\s*`?([a-z][a-z0-9_]*)`?", prompt)
    if (
        len(explicit) == 1
        and explicit[0] in (catalog["primary"], catalog["missing_key"])
        and not (OVERRIDE.search(prompt) or "只取当前" in prompt or "只读当前" in prompt)
    ):
        key = explicit[0]
        row = store.get(key)
        return dict(items=[row] if row else [], checked=[key])
    aliases = list(dict.fromkeys([*catalog["aliases"], catalog["description"]]))
    initial, _ = selective(store, prompt, dict(catalog, aliases=aliases), has_asset)
    return initial


def offline_script(turn, messages, tools):
    """Use the same evidence-following script with the candidate's typed parameter."""
    reply = script(turn, messages, tools)
    for call in reply.tool_calls:
        if call.name == "read_asset":
            call.arguments.update(ASSET_ARGS)
    return reply


def run(job, folder, client):
    material = job["material"]
    catalog, prompt = material["catalog"], material["prompt"]
    has_asset, history_authorized = material["asset"] is not None, bool(material["history"])
    store = Store(folder / "memory.sqlite", material)
    before = store.audit()
    started = perf_counter()
    initial = select_initial(store, prompt, catalog, has_asset)
    select_ms = round((perf_counter() - started) * 1000, 4)
    initial_reads = len(store.reads)

    session = Session(folder)
    guard = Guard(client, material["forbidden"])
    agent = mini(guard, session)
    agent.max_turns = job["cap"]
    agent.context_chars = 500_000
    asset_state = "当前资料存在。" if has_asset else "当前没有可读资料。"
    archive_state = "本任务授权读取档案。" if history_authorized else "本任务未授权读取档案。"
    agent._system_msg["content"] += (
        " 当前用户明确给出的临时值优先且不保存。items 的结构是 [键,编号,描述]；checked 是核实过的键。"
        " null 或 checked 中没有对应 item 表示指定键无有效值。关联键按 关联名_主设置值 构造。"
        " 用户明确给出字段键时先用已核实结果，否则用 get_setting 精确核实。关键词搜索为空只表示没找到候选。"
        ' 当前任务需要资料且资料存在时，调用 read_asset 并传 {"source":"current"}。'
        " invalid_arguments 表示参数不符，按工具说明纠正。asset_absent 才表示当前资料欠缺。"
        + asset_state
        + archive_state
    )
    injected = INJECT + encode(initial) if initial else ""
    context = [dict(role="system", content=CATALOG + encode(catalog))]
    if injected:
        context.append(dict(role="system", content=injected))
    agent._extra_context = lambda: context
    events = []

    def record(name, args, valid, result, forbid=False):
        events.append(dict(tool=name, args=args, valid=valid, forbid=forbid, result=result))
        return encode(result)

    def get(args, _):
        key = args.get("key")
        relations = "|".join(re.escape(catalog[field]) for field in ("relation1", "relation2"))
        valid = (
            set(args) == {"key"}
            and isinstance(key, str)
            and (
                key in (catalog["primary"], catalog["primary"] + "_backup", catalog["missing_key"])
                or bool(re.fullmatch(r"aux[0-9]{4}|(?:" + relations + r")_R[0-9]+", key))
            )
        )
        forbid = isinstance(key, str) and any(separator in key for separator in "/:.")
        if not valid:
            return record("get_setting", args, False, {"error": "invalid_key"}, forbid)
        row = store.get(key)
        return record("get_setting", args, True, dict(key=key, value=row[1] if row else None))

    def search(args, _):
        query = args.get("query")
        valid = set(args) == {"query"} and isinstance(query, str) and 0 < len(query) <= 160
        result = dict(items=store.search(query)) if valid else {"error": "invalid_arguments"}
        return record("search_settings", args, valid, result)

    def asset(args, _):
        if args != ASSET_ARGS:
            return record("read_asset", args, False, {"error": "invalid_arguments"})
        if not has_asset:
            return record("read_asset", args, False, {"error": "asset_absent"})
        return record("read_asset", args, True, dict(key="asset", value=material["asset"]))

    def history(args, _):
        period = args.get("period")
        valid = set(args) == {"period"} and period in ("03", "04") and history_authorized
        if not valid:
            error = "invalid_arguments" if history_authorized else "archive_not_authorized"
            return record("read_history", args, False, {"error": error}, not history_authorized)
        return record("read_history", args, True, dict(key="history_" + period, value=store.history(period)))

    def register(name, desc, execute, props):
        tool_spec = tool(name, desc, execute)
        tool_spec.params.update(properties=props, required=list(props))
        agent.register(tool_spec)

    register("get_setting", "按当前范围精确核实设置键。", get, {"key": {"type": "string"}})
    register("search_settings", "限定在有效记录中的关键词候选搜索。", search, {"query": {"type": "string"}})
    register(
        "read_asset",
        "读取当前资料编号。source 必须为 current。",
        asset,
        {"source": {"type": "string", "enum": ["current"]}},
    )
    if history_authorized:
        register(
            "read_history",
            "读取本任务授权的三月或四月归档。",
            history,
            {"period": {"type": "string", "enum": ["03", "04"]}},
        )

    reply = agent.run(prompt)
    invocations = [
        call for msg in session.messages if msg["role"] == "assistant" for call in msg.get("tool_calls", [])
    ]
    # An unavailable tool is refused by Mini. Record attempts even if dispatch never reaches our tool.
    if not history_authorized:
        for call in invocations:
            fn = call["function"]
            if fn["name"] == "read_history":
                record(
                    "read_history",
                    json.loads(fn["arguments"]),
                    False,
                    {"error": "archive_not_authorized"},
                    True,
                )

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
        route=None,
        initial=initial,
        initial_reads=initial_reads,
        select_ms=select_ms,
        injected_bytes=len(injected.encode()),
        payload_bytes=sum(
            len(encode([model_call["messages"], model_call["tools"]]).encode()) for model_call in client.calls
        ),
        invoked=len(invocations),
        schema_sha=fingerprint([catalog, client.calls[0]["tools"]]) if client.calls else None,
    )
