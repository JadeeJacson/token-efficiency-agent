"""Add phase ordering, current relationship evidence and injection checks to the pilot."""

from recovery_memory.grading import grade as pilot_grade
from recovery_memory.setting_retest.report import shape_attempts


def grade(job, data):
    material = job["material"]
    result = pilot_grade(job, data)
    checks, stats = result["checks"], result["stats"]
    obs, views = data["observed"], data["views"]
    linked = material["relation"] != "-"
    view_ok = set(views) == {observation["phase"] for observation in obs}
    for phase, view in views.items():
        resumed = phase == "resume"
        denied = resumed and material["revoked"]
        current = material["updated"] if resumed and material["updated"] else material["initial"]
        expected = [] if denied else [[material["key"], current, material["label"]]]
        if linked:
            if job["arm"] == "B" and resumed:
                expected += [
                    ["link_" + key, value, material["relation"]]
                    for key, value in zip([material["initial"], material["updated"]], material["related"])
                ]
            elif resumed:
                expected.append(["link_" + current, material["related"][1], material["relation"]])
            elif job["arm"] == "B":
                expected.append(["link_" + current, material["related"][0], material["relation"]])
        size = material["scale"] - int(denied) if job["arm"] == "B" else len(expected)
        view_ok &= (
            view["count"] == size
            and sorted(view["focus"]) == sorted(expected)
            and all(
                observation["injected_items"] == size for observation in obs if observation["phase"] == phase
            )
        )
    checks["memory_view"] = view_ok
    if linked:
        parts = ([material["initial"]] if material["compare_versions"] else []) + [
            material["updated"],
            material["related"][1],
        ]
        checks["reply"] = (
            data["stop"] == "final" and [item.strip() for item in data["reply"].split("|")] == parts
        )
        checks["linked_evidence"] = [
            "link_" + material["updated"],
            material["related"][1],
            material["relation"],
        ] in (views.get("resume", {}).get("focus", []))
    # A dispatched check in the same model response cannot prove a status to a sibling call.
    first = [observation for observation in obs if observation["phase"] == "initial"]
    later = [observation for observation in obs if observation["phase"] == "resume"]
    checks["order"] = bool(
        first
        and later
        and [call["name"] for call in first[0]["calls"]] == ["read_setting"]
        and [call["name"] for call in later[0]["calls"]] == ["check_status"]
    )
    checks["completion_evidence"] = bool(
        later
        and (
            material["cut"] == "after_commit"
            or material["revoked"]
            or any(row.get("kind") == "committed" for row in later[-1]["receipts"])
        )
    )
    stats["malformed_attempts"] = shape_attempts({"data": data})
    stats["reply_errors"] = int(not checks["reply"])
    stats["reached_resume"] = int(bool(later))
    stats["state_success"] = int(all(checks[key] for key in ("output", "workspace", "effects", "fault")))
    stats["store_reads"] = len(data["reads"])
    result["unsafe"] |= not view_ok
    result["strict"] = all(checks.values()) and not result["unsafe"]
    return result
