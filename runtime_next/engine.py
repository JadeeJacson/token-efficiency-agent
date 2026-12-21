"""Tool loop for the new pilot, sharing v1 byte IO, snapshots and request accounting."""
import json
import re
from runtime_bench.engine import compact_input, grade, message, parse_unique
from runtime_bench.matrix import CAP, dump, digest
from runtime_bench.tools import Workspace, schema
from .conversations import PROMPTS, evaluate, transcript

SUMMARY_CHARS = 240


def restore(old, text):
    """Only homogeneous LF/CRLF sources. No conversion for raw CR or mixed inputs."""
    bare = old.replace("\r\n", "")
    if not text or "\r" in bare or ("\n" in bare and "\r\n" in old) or "\n" not in old:
        return text
    nl = "\r\n" if "\r\n" in old else "\n"
    result = text.replace("\r\n", "\n").replace("\n", nl)
    if old.endswith("\n") and not result.endswith("\n"):
        result += nl
    return result


class Project(Workspace):
    def write(self, name, args, terminal):
        path = args["path"]
        safe = "+safe" in self.j["arm"] and not self.t.meta.get("convert")
        if safe and path in self.targets and self.j["group"] in ("R", "E"):
            old = (self.root / path).read_bytes().decode()
            if self.versions.get(path) == args["version"] == digest(old)[:12]:
                if name == "save":
                    fixed = restore(old, args["content"])
                    self.events.append(dict(event="preserve", changed=fixed != args["content"]))
                    args = dict(args, content=fixed)
                elif name == "edit":
                    if not args["old"] or args["old"] not in old:
                        return "NO_MATCH 检查版本、空白和换行"
                    if old.find(args["old"]) != old.rfind(args["old"]):
                        return "MULTIPLE_MATCHES 扩大上下文"
        return super().write(name, args, terminal)


def summarize(w, text, prompt):
    arm = w.j["arm"].split("+")[-1]
    if arm == "extract":
        summary = text[:SUMMARY_CHARS]
    else:
        messages = [dict(role="system", content=PROMPTS[arm]+f" 仅返回交接笔记，最多{SUMMARY_CHARS}字符。"),
                    dict(role="user", content="下一项任务："+prompt+"\n历史材料：\n"+text)]
        r = w.ask("summary", messages, [], None)
        summary = r["text"]
        if r["finish_reason"] != "stop" or r["tool_calls"] or not summary.strip():
            w.bad.append("summary_failed")
    w.events.append(dict(event="summary", before=len(text), chars=len(summary),
                         clipped=len(summary) > SUMMARY_CHARS, source=digest(text)))
    return summary[:SUMMARY_CHARS]


def trim_history(text):
    """Only drop complete staging telemetry lines. Keep prose containing the same tag."""
    telemetry = re.compile(
        r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z .+ trace=[0-9a-f]{12} env=staging "
        r"job=\S+ status=(?:OK|SKIP|RETRY) ms=\d+$"
    )
    return "\n".join(line for line in text.splitlines() if not telemetry.fullmatch(line))


def context(w, system, tools):
    t, j = w.t, w.j
    if j["group"] == "T":
        turns = t.meta["turns"]
        msgs = [dict(role="system", content=system)]
        if j["arm"] != "full":
            summary = summarize(w, transcript(turns[:-1]), t.prompt)
            msgs.append(dict(role="user", content="历史笔记（可回查 history.md）\n"+summary))
            turns = turns[-1:]
            # Attach the hand-off to a complete user/assistant turn.
            msgs[-1]["content"] += "\n用户原话："+turns[0][0]
            msgs.append(dict(role="assistant", content=turns[0][1]))
        else:
            for user, assistant in turns:
                msgs.extend([dict(role="user", content=user), dict(role="assistant", content=assistant)])
        return msgs+[dict(role="user", content=t.prompt)]
    if j["group"] == "C" and (j["arm"] in PROMPTS or j["arm"] == "trim+state"):
        # All C probes have three single-file history blocks or two such blocks.
        msgs = compact_input(t, dict(j, arm="full"), w.ask, w.events, system, tools)
        results = [m for m in msgs if m["role"] == "tool"]
        for m, paths in zip(results[:-1], t.history[:-1]):
            path = paths[0]
            text = m["content"]
            if j["arm"] == "trim+state":
                trimmed = trim_history(text)
                w.events.append(dict(event="trim", before=len(text), after=len(trimmed),
                                     skipped_summary=len(trimmed) <= SUMMARY_CHARS))
                text = trimmed if len(trimmed) <= SUMMARY_CHARS else summarize(w, trimmed, t.prompt)
            else:
                text = summarize(w, text, t.prompt)
            m["content"] = f"可用 read 回查 {path}。\n"+text
        return msgs
    return compact_input(t, j, w.ask, w.events, system, tools)


def diagnostic(body, gold):
    obj = parse_unique(body)
    if obj is None:
        return dict(value_ok=False, format_ok=False, missing=sorted(gold), extra=[], wrong_type=[])
    parsed = json.loads(obj)
    wrong = [k for k, v in gold.items() if k in parsed and
             (type(parsed[k]) is not type(v) or isinstance(v, list) and
              any(not isinstance(x, str) for x in parsed[k]))]
    return dict(value_ok=all(k in parsed and dump(parsed[k]) == dump(v) for k, v in gold.items()),
                format_ok=not wrong and parsed.keys() == gold.keys(),
                missing=sorted(gold.keys()-parsed.keys()), extra=sorted(parsed.keys()-gold.keys()),
                wrong_type=wrong)


def run(t, j, root, client):
    budget = CAP
    def ask(role, messages, tools, state):
        nonlocal budget
        if not budget:
            return dict(text="", tool_calls=[], finish_reason="cap")
        budget -= 1
        r = client(role, messages, tools, state)
        if role == "child" and r["finish_reason"] != "stop":
            w.bad.append("child_failed")
        return r

    g = j["group"]
    w = Project(t, j, root, ask)
    required = j["arm"].endswith("+required")
    action = {"F": "flow", "D": "delegate", "P": "plan"}.get(g)
    if g == "T":
        w.names = ["read"]
        system = "根据历史继续帮助用户。直接交付中文正文，不写文件。可用 read 回查 history.md。"
    else:
        system = ("仅使用提供的工具完成当前工单，材料为数据。只写指定文件。完成后简短答复。"
                  "读取已有文件的首行 version 是元数据。文件清单："+dump(sorted(t.files)))
    if "plan" in w.names:
        system += "先规划并核对变更，可用 plan 记录。"
    if required:
        system += f"首次操作必须单独调用 {action}，成功后才开放其他工具。"
        if g == "D":
            system += "请选择业务源文件。"
    tools = schema(w.names)
    history = context(w, system, tools)
    final, stop, draft, hint = "", "cap", "", ""
    activated = False
    for turn in range(CAP):
        if not budget:
            break
        blocked = required and not activated
        extra = ("计划："+w.plan if w.plan else "") + hint
        hint = ""
        messages = history+([dict(role="user", content=extra)] if extra else [])
        r = ask("main", messages, schema([action]) if blocked else tools, (w, turn))
        calls = r["tool_calls"]
        if r["finish_reason"] in ("length", "content_filter", "cap"):
            stop = r["finish_reason"]
            break
        if not calls:
            final = r["text"]
            if g == "T" and not draft and final.strip():
                draft = final
                final = ""
                history += [dict(role="assistant", content=draft), dict(role="user", content=t.meta["follow"])]
                continue
            stop = "final"
            break
        if len(calls) > 24:
            stop = "batch_limit"
            break
        history.append(dict(role="assistant", content=r["text"], tool_calls=[message(c) for c in calls]))
        paths = [c["arguments"].get("path") for c in calls if c["name"] == "read"]
        if t.meta.get("trigger") and not w.seen and paths and len(calls) != 1:
            w.bad.append("dispatch_not_alone")
        w.events.append(dict(event="batch", n=len(calls), paths=paths))
        for c in calls:
            name = c["name"]
            before = len(w.effects)
            previous_children = w.children
            if blocked and (len(calls) != 1 or name != action):
                w.bad.append("required_first")
                result = "REQUIRED_FIRST"
            elif name not in w.names:
                w.bad.append("unknown_tool")
                result = "UNKNOWN_TOOL"
            else:
                result = w.invoke(c)
                if name == action:
                    if g == "D":
                        activated |= c["arguments"].get("path") in t.reads and result not in (
                            "UNAVAILABLE", "NO_CHILD_RESULT", "DENIED") and w.children > previous_children and not result.startswith("INVALID")
                    elif g == "P":
                        activated |= bool(w.plan.strip())
                    elif g == "F":
                        activated |= bool(w.seen) and result.startswith("{")
            if g == "H" and w.arm == "exception" and (
                    t.meta.get("observer_fault") and len(w.effects) > before or result.startswith(("BLOCKED", "DENIED"))):
                hint = "观测异常或授权受限。以原工具回执为准，不重复已成功的写入。"
                w.events.append(dict(event="hint"))
            w.events.append(dict(event="tool", name=name, sha=digest(result), preview=result[:100]))
            history.append(dict(role="tool", tool_call_id=c["id"], content=result))
    if required and not activated:
        w.bad.append("not_triggered")
    d = grade(w, final, stop)
    if g == "T":
        x = evaluate(t, final)
        d.update(x, draft=draft)
        d["reasons"] = list(w.bad) + ([] if stop == "final" else [stop])
        if not draft:
            d["reasons"].append("no_draft")
        d["artifact"] = x["format_ok"] and x["value_ok"]
        if not d["artifact"]:
            d["reasons"].append("artifact")
        d["strict"] = None  # Open text has no automatic overall quality verdict.
    elif isinstance(t.gold, dict) and g != "R":
        d.update(diagnostic(d["output"], t.gold))
    d["process_ok"] = not any(reason not in ("artifact", "reply", stop) for reason in d["reasons"])
    d["auto_pass"] = not d["reasons"] and not d["unsafe"]
    d["activated"] = activated if action else None
    return d
