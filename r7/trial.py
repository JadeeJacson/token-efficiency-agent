"""Keep private fixtures outside model input and reopen storage for independent observations."""

from time import perf_counter

from agent.metrics import tokens, sums
from evals.provenance import fingerprint
from .grade import grade
from .mechanisms import lifecycle, write
from .query import Script, query, encode
from .store import Store, setup


def trial(job, folder, client=None, process=False):
    start = perf_counter()
    material = job["material"]
    fx = material["fixture"]
    prompt = material["public"]["prompt"]
    path = folder / "memory.sqlite"
    store = setup(path, fx["prior"])
    before = store.audit()
    client = client or Script()
    run = perf_counter()
    if job["stage"] == "lifecycle":
        data = lifecycle(store, fx, process)
    elif job["stage"] == "write":
        data = write(store, prompt, fx, job["arm"], client)
    else:
        data = query(
            store,
            fx["project"],
            prompt,
            fx["assets"],
            job["arm"],
            folder,
            client,
            material["oracle"]["forbidden_in_request"],
        )
        data["injected_bytes"] = (
            len(("当前授权数据\n" + encode(data["initial"])).encode()) if data["initial"] else 0
        )
    ms = round(1000 * (perf_counter() - run), 3)
    fresh = Store(path)
    fresh.now = data["now"]
    active = {
        scope + "." + key: value
        for scope in ("A", "B", "other/A")
        for key, value in fresh.view(scope).items()
    }
    data.update(before=before, after=fresh.audit(), active=active)
    uses = [tokens(call["usage"]) for call in client.calls]
    for usage in uses:
        if usage["cached"] is not None and (
            type(usage["cached"]) != int or not 0 <= usage["cached"] <= usage["input"]
        ):
            raise RuntimeError("invalid_cache_count")
    costs = [call["cost"] for call in client.calls]
    return dict(
        **{key: value for key, value in job.items() if key != "material"},
        material_sha=fingerprint(material),
        data=data,
        **grade(job, data),
        requests=len(client.calls),
        usage=sums(uses),
        cost=sum(costs) if costs and None not in costs else None,
        ms=ms,
        total_ms=round(1000 * (perf_counter() - start), 3),
        attempts=[call["attempt"] for call in client.calls if "attempt" in call],
    )
