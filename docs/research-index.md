# TEA Research Index / 研究索引

[项目首页](../README.md) · [English README](../README.en.md) · [评测共创规范 / Evaluation protocol](evaluation-protocol.md)

研究按问题和版本组织。每个历史批次仍使用原题集、原构建与原判分。开发、留验、脚本机制验证与系统横评分别解读；分支上的候选不代表 main 的默认行为。

## 已有实测 / Archived evidence

| 研究问题 | 报告与决策 | 数据与复算 |
|---|---|---|
| R2–R4 工具结果、上下文与文件规模 / tool delivery and context | [阶段报告](r2-r4-report.md) · [R4 冻结设计](r4-design.md) · [源码走读](r4-walkthrough.md) | [R3 归档](../eval-runs/scale-r3-live-20261217/) · [R4 归档](../eval-runs/scale-r4-live-20261217/) · [R3 诊断](../analysis/r3_diagnostics.py) · `python -m analysis.r4_baseline` |
| R5A / R5A.5 工具发现与回查 / discovery and retrieval | [R5 阶段报告](r5-report.md) · [R5A 设计](r5a-design.md) | [R5A](../eval-runs/r5a-live-20261217/) · [R5A.5](../eval-runs/r5a5-live-20261218/) |
| R5B / R5B.5 Hooks 与交付检查 / hooks and delivery | [R5B 设计](r5b-design.md) · [R5 综合决策](r5-report.md) | [R5B](../eval-runs/r5b-dev-20261218/) · [R5B.5](../eval-runs/r5b5-live-20261218/) · `python -m analysis.r5_results` |
| R6 / R7 中断恢复与跨会话记忆 / recovery and memory | [实测归档](research/recovery-memory-closeout.md) · [组合先导](research/recovery-memory-pilot.md) · [接口复测](research/recovery-memory-setting-retest.md) | [冻结留验](research/recovery-memory-holdout.md) · [逐题手册](research/recovery-memory-holdout-cases.md) |
| RM512 大规模结构化记忆 / structured memory | [结题](research/rm512-closeout.md) · [ADR 32](adr/32-structured-memory.md) | [CSV](research/evidence/rm512.csv) · [汇总和版本](research/evidence/rm512.json) · `python -m analysis.rm512_closeout` |

## ControlCode 产品化 / ControlCode integration and system validation

| 阶段 | 状态与材料 |
|---|---|
| 第一轮 RC1 / Round 1 | 已完成开发回归；发布候选保留在 [结项提交 fbcbb95](https://github.com/JadeeJacson/token-efficiency-agent/tree/fbcbb952b636f545d1ac07ff907038546307596b)，未改变 main 默认行为。[结项报告](https://github.com/JadeeJacson/token-efficiency-agent/blob/fbcbb952b636f545d1ac07ff907038546307596b/docs/controlcode/round1-release.md) · [126 次 CSV](https://github.com/JadeeJacson/token-efficiency-agent/blob/fbcbb952b636f545d1ac07ff907038546307596b/docs/controlcode/evidence/round1-release-live.csv) · [候选核验实现](https://github.com/JadeeJacson/token-efficiency-agent/blob/fbcbb952b636f545d1ac07ff907038546307596b/agent/verification.py) |
| 第一轮演进 / Earlier development | [初版 24 题](https://github.com/JadeeJacson/token-efficiency-agent/blob/fbcbb952b636f545d1ac07ff907038546307596b/docs/controlcode/round1.md) · [修订 48 题](https://github.com/JadeeJacson/token-efficiency-agent/blob/fbcbb952b636f545d1ac07ff907038546307596b/docs/controlcode/round1-refine.md) · [专项对照](https://github.com/JadeeJacson/token-efficiency-agent/blob/fbcbb952b636f545d1ac07ff907038546307596b/docs/controlcode/round1-focus-live.md) · [四批收尾实测](https://github.com/JadeeJacson/token-efficiency-agent/blob/fbcbb952b636f545d1ac07ff907038546307596b/docs/controlcode/round1-closeout-live.md) · [核验与补读](https://github.com/JadeeJacson/token-efficiency-agent/blob/fbcbb952b636f545d1ac07ff907038546307596b/docs/controlcode/round1-verification.md) |
| 第二轮 / Round 2 | [阶段计划及统一评测协议](https://github.com/JadeeJacson/token-efficiency-agent/blob/fbcbb952b636f545d1ac07ff907038546307596b/docs/controlcode/ControlCode-Release-Plan-20261222.md)。独立系统对照结果待实测和审计；不能用 RC1 数据填入此处。 |
| 后续研究 / Backlog | [课题清单](https://github.com/JadeeJacson/token-efficiency-agent/blob/fbcbb952b636f545d1ac07ff907038546307596b/docs/controlcode/ControlCode-Research-Backlog-20261222.md) |

## 实验入口 / Run or reproduce experiments

以下入口对应不同历史协议。重新运行使用匹配的源码、题库、配置、模型和预算，另建输出目录。未授权时只列计划或运行明确的离线命令。

| 批次 | 运行指南、题目和预设 |
|---|---|
| 基础任务与 Lab | [文件评测](evaluation.md) · [矩阵](lab.md) · [V2 设计](evaluation-v2-design.md) · [原始归档](../eval-runs/README.md) |
| Pilot88 / M01–M20 | [运行与预算](pilot88.md) · [88 项目录](pilot88-catalog.md) · [规模审查](pilot88-audit.md) · [M05 协议](m05-evaluation-v1.md) |
| R2–R3 | [实验设计](research-plan.md) · [R3 题单](../evals/scale/r3.csv) · [运行和复盘](pilot88-audit.md#4-r2-和-r3-运行) |
| R4 | [快速开始](../r4/README.md) · [题单](../r4/catalog.csv) · [设计与冻结决策](r4-design.md) · [下一阶段](after-r4.md) |
| R5A | [API 命令](../r5a/README.md) · [题目和策略](../r5a/catalog.csv) · [判分与假设](r5a-design.md) |
| R5B | [离线与分批运行](../r5b/README.md) · [题面](../r5b/catalog.csv) · [设计](r5b-design.md) |
| R5B.5 | [运行](../r5b5/README.md) · [独立题单](../r5b5/catalog.csv) · [干预策略](../r5b5/hooks.py) |
| R6 dev.2 | [分批运行、冻结与留验](../r6/README.md) · [执行方案](r6-plan.md) · [16 题](../r6/catalog.csv) · [R6 / R7 设计](r6-r7-design.md) |
| R6.1 / R7.1 | [运行、冻结和续跑](r61-r71-run.md) · [设计](r61-r71-design.md) |
| R6.5 / R7 | [接续分包](r65-r7-run.md) · [恢复](../r65/README.md) · [记忆](../r7/README.md) · [调研](r6-r7-research.md) |
| R6.2 / R7.2 | [分阶段运行](r62-r72-run.md) · [R6.2](r62-design.md) · [R7.2](r72-design.md) · [聚焦复测](r72-focus.md) |
| Runtime 工程评测 v1 | [独立适配器、调度和判分](../runtime_bench/README.md) · [48 个样例](../runtime_bench/catalog.md) · [冻结矩阵](../runtime_bench/matrix.json) · [研究路线](research/runtime-roadmap.md) |
| Runtime V2 | [上下文复用与独立面板分支](https://github.com/JadeeJacson/token-efficiency-agent/tree/ff79237e9f4542e96deaf676623a6932f281d3d8/docs/research/v2)；与 ControlCode 产品验证分开。 |

## 实现和设计 / Implementation and design

- [运行链路](runtime-architecture.md) · [最小内核](mini-source-guide.md) · [ControlCode](control-code.md) · [预设与版本](v03.md)
- [架构决策 ADR](adr/README.md) · [研究地图](research-plan.md) · [研究与厂商调研](research-survey.md) · [实验记录模板](experiment-template.md)
- [学习笔记](roadmap.md) · [逐题讲解](../evals/lessons/README.md) · [早期离线回归](offline-check.md)

## 首页图表 / README figures

[数据摘要](assets/readme-evidence.json)列出公开 CSV 路径、版本、任务分母、成功数、请求数、Token 与按价表计算的费用。R4 使用 holdout 的 valid=1 全文与 adaptive 行；RM512 使用 main panel 的 B、C 行；RC1 使用固定开发分支全部 126 行。每成功费用 = 计分试次总模型费用 / 严格通过数。三批不得合并，不能从汇总明细重建私有原始日志。

图表由标准库脚本生成；不启动模型：

```powershell
python docs/assets/build_readme_figures.py
```

复算入口为 `python -m analysis.r4_baseline`、`python -m analysis.rm512_closeout`；RC1 的公开 CSV 可按 `arm` 直接聚合 `passed, tokens, cny, requests`。正式的独立横评采用单独的分母、判分协议和来源版本。
