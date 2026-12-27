"""Prepare an integrity-checked Linux x64 npm cache outside the tracked source tree."""

import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import time
import tarfile
import httpx

HERE = Path(__file__).resolve().parent
CACHE = HERE.parents[1] / "eval-runs/local/cc-r2-prep/npm"


def selected(rule, target):
    return not rule or (
        target in rule
        or (all(constraint.startswith("!") for constraint in rule) and "!" + target not in rule)
    )


def resume_large(client, url, temp, size):
    """Append only contiguous verified byte ranges. Check full archive integrity afterwards."""
    with client.stream("GET", url, headers={"Range": "bytes=0-0"}) as response:
        if response.status_code != 206:
            return False
        total = int(response.headers["content-range"].split("/")[-1])
    if size >= total:
        return False
    chunk = 1048576

    def read(start):
        end = min(total, start + chunk) - 1
        part = f"{start}-{end}"
        current_response = client.get(url, headers={"Range": "bytes=" + part})
        if (
            current_response.status_code != 206
            or current_response.headers.get("content-range") != f"bytes {part}/{total}"
            or len(current_response.content) != end - start + 1
        ):
            raise ValueError("unexpected range response")
        return current_response.content

    with ThreadPoolExecutor(8) as pool, temp.open("ab") as out:
        for block in pool.map(read, range(size, total, chunk)):
            out.write(block)
    return True


def fetch(client, pair):
    sha, url = pair
    dest = CACHE / (sha + ".tgz")
    if dest.exists() and hashlib.sha512(dest.read_bytes()).hexdigest() == sha:
        return
    for attempt in range(3):
        try:
            temp = dest.with_suffix(".part")
            size = temp.stat().st_size if temp.exists() else 0
            if not (size and resume_large(client, url, temp, size)):
                with client.stream("GET", url) as response:
                    response.raise_for_status()
                    with temp.open("wb") as out:
                        for block in response.iter_bytes():
                            out.write(block)
            if hashlib.sha512(temp.read_bytes()).hexdigest() != sha:
                raise ValueError("incorrect integrity")
            temp.replace(dest)
            return
        except Exception as exc:
            if attempt == 2:
                raise RuntimeError(url) from exc
            time.sleep(2 + attempt)


def main():
    CACHE.mkdir(parents=True, exist_ok=True)
    lock = json.loads((HERE / "package-lock.json").read_bytes())
    todo = {}
    for key, entry in lock["packages"].items():
        if not key or not all(
            selected(entry.get(field), value)
            for field, value in (("os", "linux"), ("cpu", "x64"), ("libc", "glibc"))
        ):
            continue
        url = entry["resolved"]
        if not url.startswith("https://registry.npmjs.org/") or not entry["integrity"].startswith("sha512-"):
            raise ValueError(key)
        sha = base64.b64decode(entry["integrity"][7:], validate=True).hex()
        todo[sha] = url
        entry["resolved"] = f"file:/packs/{sha}.tgz"
    errors = []
    with httpx.Client(timeout=55, follow_redirects=True) as client, ThreadPoolExecutor(16) as pool:
        pending = [pool.submit(fetch, client, pair) for pair in todo.items()]
        for index, future in enumerate(as_completed(pending), 1):
            if future.exception():
                errors.append(str(future.exception()))
            if index % 100 == 0:
                print(index, "/", len(todo), "processed", flush=True)
    if errors:
        raise RuntimeError(errors[:8])
    (CACHE / "package-lock.json").write_text(json.dumps(lock), encoding="utf8")
    # The binary digest is also listed by the pinned MiniMax native verifier.
    archive = CACHE.parent / "sqlite.tar.gz"
    if not archive.exists():
        url = (
            "https://github.com/WiseLibs/better-sqlite3/releases/download/"
            "v12.11.1/better-sqlite3-v12.11.1-node-v137-linux-x64.tar.gz"
        )
        result = httpx.get(url, timeout=60, follow_redirects=True)
        result.raise_for_status()
        archive.write_bytes(result.content)
    if (
        hashlib.sha256(archive.read_bytes()).hexdigest()
        != "99c43785639d5d3690c396ba245ee680ac8b469a46b19233a3546f0eb7f8e312"
    ):
        raise ValueError("SQLite archive mismatch")
    with tarfile.open(archive) as tarball:
        data = tarball.extractfile("build/Release/better_sqlite3.node").read()
    if hashlib.sha256(data).hexdigest() != "45cb92a176fb758533db6d9a343acdfc73e4de27ac4c20a0cb2a6fb5be3e84f2":
        raise ValueError("SQLite binary mismatch")
    (CACHE.parent / "better_sqlite3.node").write_bytes(data)
    print(len(todo), "verified")


if __name__ == "__main__":
    main()
