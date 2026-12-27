# 研究索引 / Research index

[项目首页](../README.md) · [English](../README.en.md) · [结果总览](results.md) · [全部题集](../evals/README.md) · [数据目录](../eval-runs/README.md)

## 从运行结果找到实现 / From results to code

| 问题 · Question | 实测与边界 · Findings | 实现与数据 · Implementation and evidence |
|---|---|---|
| 同模型下，各系统如何完成任务 · Same-model comparison | [Dev12 与 Similar4](controlcode/round2-stage-closeout.md) · [预定目标](controlcode/round2-dev12.md) | [四方首测](../eval-runs/controlcode/round2-dev12-full-20261226/) · [TEA 复测](../eval-runs/controlcode/round2-tea-only-20261227/) · [逐请求校验](../analysis/round2.py) |
| 为什么写后还会漏交 · Write receipts | [读写决策](adr/40-tea-write-receipts.md) · [评测协议](controlcode/protocol.md) | [候选策略](../agent/candidate.py) · [版本与核验](../agent/guarded_files.py) · [公开三题](../evals/control_round2/pilot/README.md) |
| 多一次验证的价值 · Delivery verification | [RC1](controlcode/round1-release.md) · [第一轮历史设计](https://github.com/JadeeJacson/token-efficiency-agent/tree/fbcbb952b636f545d1ac07ff907038546307596b/docs/controlcode) | [核验实现](../agent/verification.py) · [126 条明细](../eval-runs/controlcode/round1-release-live.csv) |
| 工具输出应该给多少 · Context and retrieval | [R2–R4](r2-r4-report.md) · [R3 诊断](../analysis/r3_diagnostics.py) | [R4 题目](../evals/r4/catalog.csv) · [R4 逐次数据](../eval-runs/scale-r4-live-20261217/trials.csv) |
| 何时回查或补救 · Tool discovery and repair | [R5](r5-report.md) · [R5A](../evals/r5a/README.md) · [R5A.5](../evals/r5a5/README.md) | [R5B](../evals/r5b/README.md) · [R5B.5](../evals/r5b5/README.md) · [复算](../analysis/r5_results.py) |
| 何时加载记忆 · Recovery and memory | [R6/R7](research/recovery-memory-closeout.md) · [RM512](research/rm512-closeout.md) | [策略选择](adr/32-structured-memory.md) · [配对明细](../eval-runs/recovery-memory/rm512.csv) |
| 组合策略能否迁移 · Runtime integration | [Runtime v1](../runtime_bench/README.md) · [判分反例](../evals/suites/runtime_examples/README.md) | [分组表](../eval-runs/runtime-v1/) · [早期批次](../eval-runs/history/index.csv) |

## 单项实验 / Controlled studies

![R4 and RM512](assets/efficiency.zh.svg)

![Control Code RC1](assets/rc1.zh.svg)

每成功费用等于计分试次总模型费用除以严格成功数。各图分别使用该实验的基线。R4 取有效留出，RM512 取主面板，RC1 包含 14 道回归题的重复采样。不要把这些样本合算成一个通过率。

## 复核 / Reproduction

[图表摘要](assets/readme-evidence.json)中的路径相对于各自的历史提交。Dev12 图直接读取两批公开汇总表。[维护指南](maintenance.md)说明归档路径、冻结源码和完整回归。下列命令在仓库根目录离线运行。

```bash
python -m analysis.round2
python -m analysis.r4_baseline
python -m analysis.rm512_closeout
python docs/assets/build_readme_figures.py
```

[学习题目](../evals/lessons/README.md) · [Pilot88](../evals/pilot/CATALOG.md) · [早期研究文档快照](https://github.com/JadeeJacson/token-efficiency-agent/tree/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/docs) · [评测规范](evaluation-protocol.md)
