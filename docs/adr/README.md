# 设计决策

[项目文档](../README.md) · [运行时](../runtime-architecture.md) · [新增决策模板](template.md)

按决策实际发生的顺序保留版本。实验开关以 [workspace](../../agent/presets.py) 的当前默认值为准。

## 运行时与评测基线

| 记录 | 当前选择 | 对应实现 |
| --- | --- | --- |
| 01–06 · 请求与会话 | 完整响应通过协议校验后才执行工具。中断恢复只补齐内存视图，执行结果未知时先核实 | [模型](../../agent/model.py) · [循环](../../agent/loop.py) · [会话](../../agent/session.py) |
| 07–12 · 权限与工具 | 逐项确认，工作区隔离由宿主提供。长输出先交付预览，需要时查原始快照 | [策略](../../agent/policy.py) · [版本检查](../../agent/guarded_files.py) · [交付](../../agent/delivery.py) |
| 13–18 · 上下文和执行 | 压缩、检索、显式状态、规划和委派分别设对照组，保留调用与结果的配对 | [Lab 运行时](../../lab/runtime.py) · [上下文](../../lab/policies.py) |
| 19–25 · 验收和计量 | 产物、权限、过程分别核对。日志和终态分开保存，重判不改原分，用量缺失保持未知 | [判分](../../evals/tasks.py) · [版本](../../evals/provenance.py) · [元评测](../../lab/meta.py) |
| 26–28 · 配对与模型 | 同一材料共享任务和真值，分开报告脚本对照、模型研究、开发集和留验 | [配对](../../lab/paired.py) · [模型](../../lab/models.py) · [V2.1](../../evals/suites/v2_1_dev.py) |

[01–28 原始记录与当时的测试路径](https://github.com/JadeeJacson/token-efficiency-agent/tree/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/docs/adr)

## 从单项机制到完整智能体

| 问题 | 记录 | 实测依据 |
| --- | --- | --- |
| 什么时候允许一次补救 | [29 交付检查](29-delivery-hooks.md) | [R5](../r5-report.md) |
| 操作是否已发生，设置是否仍然有效 | [30 恢复协议](30-recovery-memory.md) · [31 撤销与在途请求](31-recovery-memory-evidence.md) · [32 结构化记忆](32-structured-memory.md) | [R6/R7](../research/recovery-memory-closeout.md) · [RM512](../research/rm512-closeout.md) |
| 四个命令行智能体如何公平比较 | [33 原生工具](33-selfset-native.md) · [34 压力分层](34-selfset-stress.md) · [35 上下文](35-selfset-context.md) · [36 校准](36-selfset-calibration.md) | [早期校准](../controlcode/round2-calibration-review.md) |
| 怎样减少无效的缓存失效 | [37 轮次标签](37-tea-prefix.md) · [38 稳定历史](38-cache-history.md) | [缓存对照](../../evals/cache_ab/README.md) |
| 逐轮验收能否发现未交付 | [39 四方试跑](39-four-agent-pilot.md) | [三题试跑](../controlcode/round2-pilot.md) |
| 怎样减少长流程的重复操作 | [40 合批与写后核对](40-tea-write-receipts.md) | [Dev12 复测](../controlcode/round2-stage-closeout.md) |
