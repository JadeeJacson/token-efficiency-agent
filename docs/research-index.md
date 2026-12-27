# 研究索引 / Research index

[项目首页](../README.md) · [English](../README.en.md) · [结果总览](results.md) · [全部题集](../evals/README.md) · [数据目录](../eval-runs/README.md)

## 从架构到系统实测 / From architecture to system trials

[评测台架构](../README.md#评测台架构) · [逐组指标](metrics.md) · [English metrics](metrics.en.md) · [推理与工具循环](runtime-architecture.md)

| 问题 · Question | 实测与边界 · Findings | 实现与数据 · Implementation and evidence |
|---|---|---|
| 工具输出应该给多少 · Context and retrieval | [R2–R4](r2-r4-report.md) · [R3 诊断](../analysis/r3_diagnostics.py) | [R4 题目](../evals/r4/catalog.csv) · [R4 逐次数据](../eval-runs/scale-r4-live-20261217/trials.csv) |
| 何时回查或补救 · Tool discovery and repair | [R5](r5-report.md) · [R5A](../evals/r5a/README.md) · [R5A.5](../evals/r5a5/README.md) | [R5B](../evals/r5b/README.md) · [R5B.5](../evals/r5b5/README.md) · [复算](../analysis/r5_results.py) |
| 何时加载记忆 · Recovery and memory | [R6/R7](research/recovery-memory-closeout.md) · [RM512](research/rm512-closeout.md) | [策略选择](adr/32-structured-memory.md) · [配对明细](../eval-runs/recovery-memory/rm512.csv) |
| 组合策略能否迁移 · Runtime integration | [Runtime v1](../runtime_bench/README.md) · [判分反例](../evals/suites/runtime_examples/README.md) | [分组表](../eval-runs/runtime-v1/) · [早期批次](../eval-runs/history/index.csv) |
| 多一次验证的价值 · Delivery verification | [RC1](controlcode/round1-release.md) · [第一轮历史设计](https://github.com/JadeeJacson/token-efficiency-agent/tree/fbcbb952b636f545d1ac07ff907038546307596b/docs/controlcode) | [核验实现](../agent/verification.py) · [126 条明细](../eval-runs/controlcode/round1-release-live.csv) |
| 为什么写后还会漏交 · Write receipts | [读写决策](adr/40-tea-write-receipts.md) · [评测协议](controlcode/protocol.md) | [候选策略](../agent/candidate.py) · [版本与核验](../agent/guarded_files.py) · [公开三题](../evals/control_round2/pilot/README.md) |
| 同模型下，各系统如何完成任务 · Same-model comparison | [Dev12 与 Similar4](controlcode/round2-stage-closeout.md) · [预定目标](controlcode/round2-dev12.md) | [四方首测](../eval-runs/controlcode/round2-dev12-full-20261226/) · [TEA 复测](../eval-runs/controlcode/round2-tea-only-20261227/) · [逐请求校验](../analysis/round2.py) |

## 图表与复算 / Figures and reproduction

首页的图表和中英文指标明细由[同一个脚本](assets/build_readme_figures.py)生成。每组单独保留分母。按下列条件筛选原始记录，再按策略汇总。各表的空白值不视为零。

| 图 | 取数范围 |
|---|---|
| [策略实验](assets/efficiency.zh.svg) | R4、R5A、R5B.5 的有效 holdout，R5A.5 的 snapshot 和 R5B 的 timing。R6.2 与 R7.2 取[归档](../eval-runs/recovery-memory/recovery-memory-20261219.json)的 holdout / all，RM512 取 main |
| [工程留验](assets/runtime.zh.svg) | [Runtime v1](../eval-runs/runtime-v1/panels.csv) 的 holdout / paired，按模块与策略聚合两档规模 |
| [组合回归](assets/rc1.zh.svg) | RC1 三组各 42 次，重复采样保留在试次分母内 |
| [完整系统](assets/dev12.zh.svg) | 三个外部客户端使用 Dev12 首测，TEA 使用单组复测。原批次 TEA 在[明细表](metrics.md#selfset-dev12)单列 |

使用 Python 3.11+ 从根目录离线复核。首条命令仅更新展示文件，第二条检查本地文档链接。其余命令核对历史账本和策略实验。[维护指南](maintenance.md)说明冻结源码和完整回归。

```bash
python docs/assets/build_readme_figures.py
python -m analysis.check_docs
python -m analysis.round2
python -m analysis.r4_baseline
python -m analysis.r5_results
python -m analysis.rm512_closeout
```

[学习题目](../evals/lessons/README.md) · [Pilot88](../evals/pilot/CATALOG.md) · [早期研究文档快照](https://github.com/JadeeJacson/token-efficiency-agent/tree/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/docs) · [评测规范](evaluation-protocol.md)
