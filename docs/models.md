# 模型实验与历史观察

[实验矩阵](lab.md) · [模型组定义](../lab/decision.py) · [题目生成](../lab/hard.py) · [评分与汇总](../lab/model_score.py) · [ADR 27](adr/27-models.md)

用同一份台账区分模型决策、工具循环和辅助调用的成本。已有实测来自特定端点、日期和样本，见[历史记录](https://github.com/JadeeJacson/token-efficiency-agent/blob/0a7a0e44e17f02f7960a2349a2775178aa2e9d75/docs/models.md)。下列命令只做判分器自检或预览。

```powershell
python -m lab.meta --suite hard
python -m lab.models --study compare --seeds 2
python -m lab.models --study agent --only flash max max-compress --group portfolio --seeds 1
```

## 选择实验

| `--study` | 改变的条件 | 核对重点 |
|---|---|---|
| compare | Flash 与 Max 直接输出 JSON | 题目、输入和生成上限一致 |
| thinking | off、low、medium、xhigh | 区分提前截断、无效 JSON 和答案错误 |
| budget | 64 至 8192 的离散预算及 free 组 | free 省略思考档与思考预算，仍受总输出限制 |
| team | 分类、证据抽取、两者组合、规则过滤 | 辅助请求一并计费，核对丢行与回退 |
| agent | 通过工具读取台账并写文件，最多八轮 | 按文件与操作范围验收，和直接决策分开统计 |
| cache | 调整台账与问题的前缀顺序 | 固定串行，检查实际缓存读数。第一条请求不保证冷缓存 |

每题一张 300 行台账。先选项目，再取最高版本，最后判断作废状态，避免复活旧记录。`portfolio` 核对组合优化，`calendar` 核对排程，`clearing` 核对逐项舍入及退款。`--seeds` 默认 2，`--split` 默认 dev，取 test 至少要 4 个种子。同题重复用 `--repeat`。

## 实测与复核

`--live` 会调用模型并可能计费，须提供全新的 `--out` 目录。默认使用[示例配置](../config.example.toml)的 flash38 与 max38。`--max-tokens` 限制每次决策的生成。`--budget` 和 `--effort` 不能同时使用。实时实验中断后按原参数加 `--resume`。

- `manifest.json` 核对配置，`tasks.json` 含真值。`results/` 保存分角色响应，工具组另有 `agent/` 轨迹。
- `decisions.csv` 逐题定位错误、证据召回和回退。`summary.json` 汇总同题差值。缓存、思考分别可能已包含在输入、输出里，避免重复计量。
- 用 `python -m lab.model_review 结果目录 --prices prices.json` 按模型核价。价格文件用实际模型名作键，各含每百万 Token 的 input、cached、output 同币种单价。缺用量时保留未知。

## 历史结果的边界

2026-12-14 的预算试跑每档仅 1 至 3 次，集中在同一组种子。低预算出现过无效 JSON。追加的 free 组里，calendar 用了 8,659 个思考 Token 仍然答错。单次成功不能确定通用预算阈值。[原始表格、修正过程和费用估算](https://github.com/JadeeJacson/token-efficiency-agent/blob/0a7a0e44e17f02f7960a2349a2775178aa2e9d75/docs/models.md)保留在原提交。

## 原生 Batch 的输入与回收

仅支持独立的直接决策。对照时另需相同配置的实时批次，以下假定保存在 `eval-runs/local/model-base`。一次工具返回决定下一轮输入，不能预先批量提交。`--workers` 是实时并发，与服务商 Batch 分开。以下操作只生成文件、读回结果，不会自动上传或提交计费作业。

```powershell
python -m lab.models --study compare --seeds 2 --batch --out eval-runs/local/model-batch
```

只把 `flash.jsonl` 与 `max.jsonl` 分开交给百炼 Batch。同一文件模型和思考设置一致。`tasks.json` 有真值，勿上传。下载两份输出文件后按实际路径执行。

```powershell
python -m lab.model_batch eval-runs/local/model-batch flash-output.jsonl max-output.jsonl
python -m lab.model_review eval-runs/local/model-base --batch eval-runs/local/model-batch
```

按带请求摘要的 custom_id 对齐，拒绝缺失、重复、错误与模型不符。第二条核对单轮请求摘要和题集，写出 `batch-vs-live.json`，方向为 Batch 减实时。云端排队时间需另记，批次的单请求延迟留空。导出固定使用两个标准模型名。
