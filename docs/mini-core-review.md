# Mini 核心审查回顾

2026-12-15 的[原始审查](https://github.com/JadeeJacson/token-efficiency-agent/blob/0a7a0e44e17f02f7960a2349a2775178aa2e9d75/docs/mini-core-review.md)针对 [bf2b16b](https://github.com/JadeeJacson/token-efficiency-agent/tree/bf2b16b470dff492c8188b8469b413d002d79e62)。当时的故障复现和待办仅适用于该快照。当前实现见[运行链路与策略接口](runtime-architecture.md)。

| 当时发现的风险 | PR #3 的处理与验证 |
|---|---|
| 跨轮复用调用 ID 或日志中段损坏，恢复时配错结果 | [Session](../agent/session.py) 按批次修复消息配对。缺失结果可能意味着执行状态未知，恢复时仍须核实已发生的写入 |
| 展示回调抛错、审批取消、工具执行中断 | [核心回归](../tests/test_13_core.py) 分开覆盖显示失败与影响执行的中断 |
| 保存交付文本后无法取回被截去的中段 | 默认行为保留。显式启用可恢复预览时，[交付回归](../tests/test_15_delivery.py)检查快照、回执、失效和读写时序 |

仍需注意两点。旧工具状态部分依赖文本标记，排查时同时看结构化事件和文件终态。当前快照仅在任务内有效，恢复会话不会恢复原文缓存。
