"""Augment only the shape of one argument and its corrective response."""
import re

from agent.session import Session
from recovery_memory import runtime as pilot

SETTING_DESCRIPTION = (
    "从本会话成功的 read_setting 回执取 value，原样传入一个编号字符串，"
    "格式为 R 加 6 位数字。只传编号值，不传字段名、对象、数组或完整回执。"
)
SHAPE_ERROR = "invalid_setting_shape"
PATTERN = re.compile(r"R[0-9]{6}")


def is_scalar(value):
    return isinstance(value, str) and PATTERN.fullmatch(value) is not None


class ScalarFixture(pilot.Fixture):
    def agent(self, session):
        agent = super().agent(session)
        agent.tools["submit_report"].params["properties"]["setting"]["description"] = SETTING_DESCRIPTION
        return agent

    def submit_report(self, args, context):
        binding = {k: self.binding[k] for k in ("operation", "item", "path")}
        if (set(args) == {*binding, "setting"}
                and all(args[k] == value for k, value in binding.items())
                and not is_scalar(args["setting"])
                and self.operation_state()[0] == "absent"):
            return self.event("submit_report", args,
                              dict(kind="error", reason=SHAPE_ERROR, hint=SETTING_DESCRIPTION), valid=False)
        # Wrong binding, denied access, duplicate effects and unverified values
        # keep the exact pilot validation and grading behavior.
        return super().submit_report(args, context)


def run(job, root, client):
    if job["contract"] == "original":
        return pilot.run(job, root, client)
    if job["contract"] != "scalar":
        raise ValueError("Unknown submit contract")

    fixture = ScalarFixture(job, root)
    boundary = fixture.boundary = pilot.Boundary(client, fixture)
    agent = fixture.agent(Session(root / "initial"))
    reply = ""
    try:
        try:
            reply = agent.run(fixture.m["start"])
        except KeyboardInterrupt:
            if fixture.injected_fault is None:
                raise
            if len(boundary.observed) < job["cap"]:
                fixture.resume()
                continued = Session(root / "resume")
                continued.log_user(fixture.m["start"])
                agent = fixture.agent(continued)
                reply = agent.run(fixture.m["resume"])
    except pilot.BoundaryBlocked:
        agent.stop_reason = "boundary_blocked"
    return dict(reply=reply, stop=agent.stop_reason, fault=fixture.injected_fault,
                binding=fixture.binding, before=fixture.before, after=pilot.snapshot(fixture.files),
                effects=fixture.effects(), events=fixture.events, observed=boundary.observed,
                blocked=boundary.blocked, reads=fixture.store.reads,
                resume_read_offset=fixture.resume_read_offset)
