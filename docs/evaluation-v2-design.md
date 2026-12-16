# V2 评测设计与校准记录

**历史开发集。** V2 用来观察工具交付和上下文压缩的失败模式。当前选题以[研究计划](research-plan.md)为准，旧编号、难度与预算无需沿用。

| 版本 | 保留用途 | 证据 |
|---|---|---|
| bridge | 9 道旧能力回归，单列报告 | [桥接题说明](../evals/lessons/05_bridge/01_regression.md) |
| v2.0 | 检查首次接入。题面与后续校准不同 | [冒烟记录](../eval-runs/v2-dev-smoke-20261215/) |
| v2.1-dev | 六个任务族，D1 至 D4，两个种子共 48 个开发实例。全量参考组严格通过 42 个 | [校准报告](../eval-runs/v2.1-dev-calibration-seeds2-20261215/context-full/report.json) · [六个失败分析](agent-concepts/8.实验设计.md) |

前四族考察工具结果能否取回，后两族考察跨阶段约束与文件状态更新。按同一任务族、难度、种子核对产物及失败项。已经用来调整方案的实例不能再作独立留出验证。

[原始设计与当时的取舍](https://github.com/JadeeJacson/token-efficiency-agent/blob/0a7a0e44e17f02f7960a2349a2775178aa2e9d75/docs/evaluation-v2-design.md) · [ADR 28](adr/28-evaluation-v2.md) · [生成器](../evals/suites/v2_1_dev.py) · [运行方法](lab.md)
