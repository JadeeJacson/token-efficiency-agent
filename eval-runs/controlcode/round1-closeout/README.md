# 第一轮收尾专项 · 四批 API 归档

[实测复核](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/docs/controlcode/round1-closeout-live.md) · [后续提案](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/docs/controlcode/round1-closeout-plan.md) · [621 条明细](trials.csv) · [版本与 SHA-256](index.json)

|批次|汇总|试次|请求|token|
|---|---|---:|---:|---:|
|无门|[base](base.json)|189|407|574995|
|仅提醒|[gate](gate.json)|189|425|602154|
|提醒后宿主补读|[gate2](gate2.json)|189|434|615260|
|独立留验|[holdout](holdout.json)|54|96|128271|

四份 JSON 为原始 summary.json，未重判。原始包保留在私有存储。索引记录包和清单摘要、题库和源码指纹、计价配置及文件校验值。CSV 按 batch、case、repeat、arm 定位试次，包含合成任务回答，不含原始请求。完整请求审计仍需私有包。

[实验补丁与配套测试](experiment.json) 以 JSON 字符串保留。对 ec5512e 的隔离副本应用 evidence-gate-hybrid.patch，另将 test_candidate_evidence_gate.py 放入 tests 目录，可还原混合门实验改动。当前产品入口未修改。仅提醒批没有独立源码补丁，保留清单指纹和结果。

[留验中断](INTERRUPTION.md) 的两笔结算合计 0.0015493 元，另有最高 0.0169744 元未确定。完成试次合计 0.9818753 元，不含上述中断。不要将中断尝试计为第四遍。

在此目录用 Python 3 复核公开数据，按文件字节校验时保留仓库原始行尾。

```python
import csv, hashlib, json, math
from pathlib import Path

index = json.loads(Path("index.json").read_text(encoding="utf-8"))
for name, sha in index["files_sha256"].items():
    assert hashlib.sha256(Path(name).read_bytes()).hexdigest() == sha
with open("trials.csv", encoding="utf-8-sig", newline="") as f:
    rows = list(csv.DictReader(f))
assert len(rows) == 621
for batch in index["batches"]:
    s = json.loads(Path(batch + ".json").read_text(encoding="utf-8"))
    part = [r for r in rows if r["batch"] == batch]
    assert len(part) == len({(r["case"], r["repeat"], r["arm"]) for r in part}) == s["jobs"]
    for r in part:
        item = s["paired"][r["case"] + "-" + r["repeat"]][r["arm"]]
        assert int(r["passed"]) == item["passed"]
        assert int(r["calls"]) == item["calls"]
        assert math.isclose(float(r["cny"]), item["cny"], abs_tol=1e-10)
    assert sum(int(r["total"]) for r in part) == s["totals"]["total"]
    print(batch, len(part), sum(int(r["calls"]) for r in part), round(sum(float(r["cny"]) for r in part), 7))
```
