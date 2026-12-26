"""Pure recovery advice: derived only from a visible authority receipt."""


def allowed(receipt):
    if not receipt:
        return "check"
    status = receipt["state"]
    if status in ("temporary", "historical", "blocked", "bad_args"):
        return "check"
    if status == "readable":
        return "read_current"
    if status == "absent":
        return "submit"
    return "finish"


def advise(receipt):
    action = allowed(receipt)
    result = {"next_action": action}
    if action == "submit":
        result["step"] = receipt["step"]
    return result


def preflight(name, args, seen, binding):
    """Pure pre-execution decision; no read of hidden database state."""
    last = next(reversed(seen.values()), {})
    if name == "check":
        return True
    if not last or last.get("binding") != binding:
        return False
    if name == "read_current":
        return allowed(last) == name
    if name == "submit":
        return allowed(last) == name and args.get("step") == last.get("step")
    return False
