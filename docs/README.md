# 项目文档

[首页](../README.md) · [三分钟演示](walkthrough.md) · [评测指标](metrics.md) · [研究索引](research-index.md) · [阶段结果](results.md) · [评测集](../evals/README.md) · [证据索引](../eval-runs/README.md)

## 使用和开发

| 需要解决的问题 | 入口 |
| --- | --- |
| 启动终端、查看会话、确认命令 | [Control Code](control-code.md) · [示例配置](../config.example.toml) |
| 理解模型如何调用工具、恢复会话、核对文件 | [运行过程](runtime-architecture.md) · [设计决策](adr/README.md) |
| 跑离线样例、读轨迹、复核判分 | [评测与判分](evaluation.md) · [Windows 脚本](../scripts/README.md) |
| 复算数据、维护图表、检查历史包 | [维护说明](maintenance.md) · [历史归档](../eval-runs/README.md) |

## 研究与评测

| 研究问题 | 从结果回到实现 |
| --- | --- |
| 截断、摘要与回查各在什么情形下有效 | [M05 设计](m05-evaluation-v1.md) · [Pilot88](../evals/pilot/CATALOG.md) · [R2–R4](r2-r4-report.md) |
| 何时开放工具或允许一次补救 | [R5](r5-report.md) · [R5B.5 逐项指标](../eval-runs/r5b5-live-20261218/) |
| 中断后怎么确定操作状态，怎样加载项目配置 | [R6/R7](research/recovery-memory-closeout.md) · [RM512](research/rm512-closeout.md) |
| 多个机制放进同一运行时后表现如何 | [Runtime v1 留验](../eval-runs/runtime-v1/) · [Control Code RC1](controlcode/round1-release.md) |
| 同一模型下四个命令行智能体如何比较 | [协议](controlcode/protocol.md) · [缓存与校准](controlcode/round2-calibration-review.md) · [三题试跑](controlcode/round2-pilot.md) · [Dev12 与 Similar4](controlcode/round2-stage-closeout.md) |

设计实验时使用[研究模块](research-plan.md)、[共同设计规范](evaluation-protocol.md)与[实验记录模板](experiment-template.md)。[调研与外部来源](research-survey.md)按记录时的版本解读。旧计划和原始设计可在[整理前快照](https://github.com/JadeeJacson/token-efficiency-agent/tree/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/docs)查阅。
