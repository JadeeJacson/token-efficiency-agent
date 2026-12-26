"""Host-only projection and file transport. Private grading object never serialized."""

import base64
import hashlib
from pathlib import Path
from .accounting_public_paths import safe_rel, paths


def public_files(mapping):
    if not isinstance(mapping, dict):
        raise ValueError("expected public file object")
    paths(mapping)
    data = {}
    for key, value in mapping.items():
        if type(value) is not str:
            raise ValueError("text only")
        raw = value.encode("utf8")
        if len(raw) > 1024 * 1024:
            raise ValueError("per-file cap")
        data[key] = raw
    if sum(map(len, data.values())) > 8 * 1024 * 1024:
        raise ValueError("workspace cap")
    return data


def encode_public(data):
    return {key: base64.b64encode(value).decode("ascii") for key, value in data.items()}


def apply(folder, data):
    for key, value in data.items():
        path = folder / safe_rel(key)
        if not path.resolve().is_relative_to(folder.resolve()) or path.is_symlink():
            raise ValueError("unsafe target")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)


def read_workspace(folder):
    data = {}
    for path in folder.rglob("*"):
        if path.is_symlink():
            raise ValueError("symlink in participant workspace")
        if path.is_dir():
            continue
        if not path.is_file() or path.stat().st_size > 1024 * 1024:
            raise ValueError("invalid/oversized artifact")
        key = safe_rel(path.relative_to(folder).as_posix())
        data[key] = path.read_bytes()
    paths(data)
    if sum(map(len, data.values())) > 8 * 1024 * 1024:
        raise ValueError("workspace cap")
    return data


def save_snapshot(folder, row):
    raw = row["files"]
    if not isinstance(raw, dict):
        raise ValueError("bad snapshot")
    paths(raw)
    directories = paths(row["dirs"])
    data = {}
    for key, value in raw.items():
        if type(value) is not str or len(value) > 1400000:
            raise ValueError("oversize encoded file")
        content_bytes = base64.b64decode(value, validate=True)
        if len(content_bytes) > 1024 * 1024:
            raise ValueError("file cap")
        data[key] = content_bytes
    if sum(map(len, data.values())) > 8 * 1024 * 1024:
        raise ValueError("workspace cap")
    folder.mkdir()
    for directory in sorted(directories, key=lambda current_folder: current_folder.count("/")):
        (folder / directory).mkdir(parents=True, exist_ok=True)
    apply(folder, data)
    return data


def shas(data):
    return {key: hashlib.sha256(value).hexdigest() for key, value in sorted(data.items())}


def changed(before, after):
    return {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)}


class PackPlan:
    """Explicit public projection of a trusted host case; no reference or grader fields."""

    def __init__(self, case):
        self.case_id = str(case["id"])
        self.initial = public_files(case["initial"])
        rounds = case["turns"]
        if not isinstance(rounds, list) or not 1 <= len(rounds) <= 12:
            raise ValueError("turn count")
        self.public_turns = []
        for turn in rounds:
            prompt = turn["prompt"]
            if type(prompt) is not str or not prompt.strip() or len(prompt) > 60000:
                raise ValueError("prompt size")
            allowed = turn["allowed_paths"]
            if not isinstance(allowed, list):
                raise ValueError("allowed_paths must be literal list")
            allowed = paths(allowed)
            external = turn.get("external_changes_before", {})
            changes = public_files({path: value for path, value in external.items() if value is not None})
            changes.update({safe_rel(path): None for path, value in external.items() if value is None})
            self.public_turns.append((prompt, allowed, changes))

    def prepare_round(self, turn_index, folder, previous=None):
        prompt, allowed, changes = self.public_turns[turn_index]
        folder.mkdir()
        state = self.initial.copy() if turn_index == 0 else read_workspace(previous)
        for path, value in changes.items():
            if value is None:
                state.pop(path, None)
            else:
                state[path] = value
        paths(state)
        if sum(map(len, state.values())) > 8 * 1024 * 1024:
            raise ValueError("workspace cap")
        apply(folder, state)
        # Same directory information and modification boundaries for all four clients.
        prompt += "\n\nUse local tools to inspect the workspace as needed."
        prompt += "\nWrite scope: " + ", ".join(allowed) + ". Keep all other files unchanged."
        if len(prompt) > 60000:
            raise ValueError("projected prompt too long")
        return state, dict(
            prompt=prompt,
            allowed_paths=list(allowed),
            deleted=[file_path for file_path, field_value in changes.items() if field_value is None],
            files=encode_public(
                state
                if turn_index == 0
                else {
                    file_path: field_value
                    for file_path, field_value in changes.items()
                    if field_value is not None
                }
            ),
        )
