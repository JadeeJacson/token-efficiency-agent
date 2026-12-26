"""Keep the R5A action/permission boundary. No access to the reference answers in dispatch."""

from evals.r5a.runtime import Pilot as Base
from evals.r5a.catalog import search
from evals.r5a.measure import assess as score


def join_query(text, query):
    """Keep the full current instruction and fit the old discover limit."""
    if not text or len(text) >= 255 or not 1 <= len(query) <= 256:
        raise ValueError("当前指令或检索词长度不符合实验限制")
    return (text + " " + query)[:256].strip()


class Pilot(Base):
    def __init__(self, model, session, job, task):
        arm = job["arm"]
        self.variant = arm
        if job["stage"] == "snapshot":
            base_arm = "D" if arm in ("gate", "gate_hint") else "E"
        else:
            base_arm = "eager" if arm == "eager" else "hybrid"
        super().__init__(model, session, dict(job, arm=base_arm), task, None)
        self.job = job
        if arm == "guided":
            self._system_msg["content"] += (
                " discover 返回的是本会话已加载工具。目标已在结果中时直接用 invoke 调用，"
                "后续可复用。没有匹配项时先核对领域、字段与环境，不能拿相似工具代替。"
            )

    def install_catalog(self):
        if self.variant in ("append", "guided"):
            self.load = self.opts["load"] = "append"
        super().install_catalog()

    def dispatch(self, key, args, ev):
        if key == "discover":
            query = args["query"].strip()
            # The session is the only source of user text. Never read task labels here.
            if self.variant in ("joined", "append", "guided"):
                current = next(
                    message["content"]
                    for message in reversed(self.session.messages)
                    if message["role"] == "user"
                )
                combined = join_query(current, query)
                args = dict(query=combined)
                ev.update(joined=True, clipped=len(current) + 1 + len(query) > 256)
            output = super().dispatch(key, args, ev)
            # The absent-tool contract checks the original model's exact query.
            ev["effective_query"] = ev["query"]
            ev["query"] = query
            return output
        output = super().dispatch(key, args, ev)
        if key == "read" and self.variant in ("hint", "gate_hint"):
            if ev["mode"] == "full":
                output = "[全文，未生成快照。不要用路径调用回查工具。]\n" + output
            else:
                output = "[仅可用本次回执的 ref 回查。]\n" + output
        return output


def assess(agent, task, error=None):
    row = score(agent, task, error)
    diag = row["diagnostics"]
    invalid = [event for event in agent.events if not event["ok"]]
    diag["invalid_recovery"] = sum(event["key"] in ("search_result", "fetch") for event in invalid)
    diag["invalid_invoke"] = sum(event["key"] == "invoke" for event in invalid)
    diag["clipped"] = sum(event.get("clipped", False) for event in agent.events)
    diag["steps"] = []
    # Offline shadow comparison only after timing and grading, never an extra API call.
    for step, goal in enumerate(task["steps"]):
        if not goal["name"]:
            continue
        events = [event for event in agent.events if event["step"] == step]
        first = next((event for event in events if "ranking" in event), None)
        correct = any(
            event.get("name") == goal["name"] and event.get("record") == goal["record"] for event in events
        )
        answer_ok = step < len(agent.replies) and agent.replies[step] == goal["answer"]
        info = dict(step=step, correct_call=correct, answer_ok=answer_ok, first_hit=None)
        if first:
            query = first["query"]
            raw = search(task["names"], query, "hybrid")
            joined = search(task["names"], join_query(task["prompts"][step], query), "hybrid")
            info.update(
                first_hit=goal["name"] in first["selected"],
                raw_hit=goal["name"] in raw[:3],
                joined_hit=goal["name"] in joined[:3],
            )
        diag["steps"].append(info)
    return row
