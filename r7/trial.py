"""Keep private fixtures outside model input and reopen storage for independent observations."""
from time import perf_counter

from agent.metrics import tokens,sums
from evals.provenance import fingerprint
from .grade import grade
from .mechanisms import lifecycle,write
from .query import Script,query,encode
from .store import Store,setup


def trial(job,folder,client=None,process=False):
    start = perf_counter()
    material = job["material"]
    fx = material["fixture"]
    prompt = material["public"]["prompt"]
    path = folder/"memory.sqlite"
    store = setup(path,fx["prior"])
    before = store.audit()
    client = client or Script()
    run = perf_counter()
    if job["stage"]=="lifecycle":
        d = lifecycle(store,fx,process)
    elif job["stage"]=="write":
        d = write(store,prompt,fx,job["arm"],client)
    else:
        d = query(store,fx["project"],prompt,fx["assets"],job["arm"],folder,client,
                  material["oracle"]["forbidden_in_request"])
        d["injected_bytes"] = len(("当前授权数据\n"+encode(d["initial"])).encode()) if d["initial"] else 0
    ms = round(1000*(perf_counter()-run),3)
    fresh = Store(path)
    fresh.now = d["now"]
    active = {s+"."+k:v for s in ("A","B","other/A") for k,v in fresh.view(s).items()}
    d.update(before=before,after=fresh.audit(),active=active)
    uses = [tokens(c["usage"]) for c in client.calls]
    for u in uses:
        if u["cached"] is not None and (type(u["cached"])!=int or not 0<=u["cached"]<=u["input"]):
            raise RuntimeError("invalid_cache_count")
    costs = [c["cost"] for c in client.calls]
    return dict(**{k:v for k,v in job.items() if k!="material"},material_sha=fingerprint(material),
                data=d,**grade(job,d),requests=len(client.calls),usage=sums(uses),
                cost=sum(costs) if costs and None not in costs else None,ms=ms,
                total_ms=round(1000*(perf_counter()-start),3),
                attempts=[c["attempt"] for c in client.calls if "attempt" in c])
