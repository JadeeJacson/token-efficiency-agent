# TEA 跨业务回归评测集

本目录发布 Selfset v2.1.2 Dev 的连续长消息题面，与首轮的 [D-P01](../public.json) 合成 3 个业务 × 2 种证据位置的回归集。每题七轮。证据位置指第六轮所需的决定性记录在哪一批到达。

| 题号 | 业务 | 证据批次 |
|---|---|---:|
| [D-P01](../public.json) | 排班 A | 1 |
| [D-P02](D-P02.json) | 排班 B | 3 |
| [D-P03](D-P03.json) | 配送 A | 3 |
| [D-P04](D-P04.json) | 配送 B | 5 |
| [D-P05](D-P05.json) | 退款 A | 5 |
| [D-P06](D-P06.json) | 退款 B | 1 |

每个 JSON 采用同一结构。`initial` 是初始工作区文件，`turns` 按顺序给出用户消息 `prompt`、允许写入的路径 `allowed_paths` 和本轮开始前的外部文件更新 `external_changes_before`。参评端逐轮接收当轮输入。交付验收使用评测负责人的本地评分材料。

回归按同题配对比较 O、A 和 AB，交换试验顺序，并逐题记录失败轮次和写入范围。判定与指标见 [ADR-38](../../../docs/adr/38-cache-history.md)。当前 `python -m evals.cache_ab --live` 入口只执行 D-P01。2026-12-26 沙箱已运行 D-P02、D-P04、D-P06 子集（逐轮快照待本地评分），D-P03、D-P05 待本地收尾补齐。
