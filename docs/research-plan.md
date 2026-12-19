# Agent 研究计划

[厂商调研](research-survey.md) · [运行架构](runtime-architecture.md) · [共同设计规范](evaluation-protocol.md) · [实验记录模板](experiment-template.md)

**目标是降低交付合格任务的总成本。** 先验收产物、权限与副作用，再比较整次任务的调用、费用与延迟。R2–R4 已完成一轮开发与留验。[阶段报告](r2-r4-report.md) 记录证据和局限，[后续路线](after-r4.md) 将上下文与 Hooks、中断恢复、跨会话记忆、工具可信度分别安排到 R5–R8。尚未更换默认策略。

## 当前归档与研究队列

恢复与记忆组合已[结题](research/rm512-closeout.md)。512 条结构化设置下，选择性加载在 48 道主留验中严格通过 48 道，每成功成本较全量降低 82.25%。[ADR 32](adr/32-structured-memory.md) 限定适用条件。后续[工程评测 v1](../runtime_bench/README.md) 使用独立版本和预算。

[R6/R7 阶段归档](research/recovery-memory-closeout.md) · [按课题管理的研究路线](research/runtime-roadmap.md) · [恢复与记忆首批评测设计](research/recovery-memory-pilot.md)

## 四个模块怎样配合

| 模块 | 负责的决策 | 先研究的取舍 | 优先参考 |
|---|---|---|---|
| **任务与验收** | 什么算交付成功，哪些操作被允许，如何复核费用 | 先定义工作区终态、禁止变化及失败分类，再校验轨迹能否解释终态 | [Anthropic 评测、τ-bench、SWE-bench](research-survey.md#任务与验收)、[Claude Code](research-survey.md#claude-code)、[Codex](research-survey.md#codex) |
| **工具与证据** | 模型如何找到工具、取得足够证据并准确修改目标 | 常用工具常驻与扩展工具按需发现，结果按类型精简并允许回查 | [Claude Code](research-survey.md#claude-code)、[Codex](research-survey.md#codex)、[MiniMax Code](research-survey.md#minimax-code)、[Cursor 与 Aider](research-survey.md#工具与证据) |
| **上下文与状态** | 哪些内容反复发送，哪些可移出，什么时候恢复 | 稳定前缀、可恢复的旧观察、独立保存有效约束，区分会话恢复与长期记忆 | [MiniMax Code](research-survey.md#minimax-code)、[Codex](research-survey.md#codex)、[Claude Code](research-survey.md#claude-code)、[Qwen Code 与 Google ADK](research-survey.md#上下文与状态) |
| **决策与执行** | 哪些工作交给模型，哪些可以合并，什么时候停 | 单体逐步调用、批量处理互相独立的读取、必要时委派有边界的子任务 | [MiniMax Code](research-survey.md#minimax-code)、[Claude Code](research-survey.md#claude-code)、[Codex](research-survey.md#codex)、[Anthropic 工具编排](research-survey.md#决策与执行) |

## 已完成 · R4

[分阶段设计](r4-design.md) · [源码走读](r4-walkthrough.md) · [冻结配置与复算](../eval-runs/scale-r4-live-20261217/)

## 历史实验 · R3

[运行与核账](pilot88-audit.md#4-r2-和-r3-运行) · [逐题规格与指纹](../evals/scale/r3.csv) · [材料与验收目标](../evals/scale/cases.py) · [实验策略](../evals/scale/r3.py)

R2 两批 API 实测合计通过 78/85。六次增量摘要丢失有效币种，一次 16K 日志索引任务失败。回查还出现过把原文件名当成快照引用的情况。独立保存状态并摘要旧观察时，配对总 Token 下降约 35%，费用却上升约 75%。首批与余批输出上限不同，1K 与 4K 之间的费用反转只用于选择复测档位。

### 阶段 0 · 消除测量歧义

- 文件用 `read(path)`，预览和历史回执给出 `ref`，仅通过 `search_result(ref, query)` 或 `fetch(ref, offset)` 回查。错误引用提示可用快照，记录纠错次数和开销。索引与预览共用 1200 字符首包预算，索引按形态去重、跨位置抽样，保留完整行。
- 同一实例共享原始材料、任务、输出上限与验收。分开看写前证据、有效状态、实际产物、越界修改与结束状态。分别统计主请求与摘要，失败和补查也计入预算。R2 保留原题与旧策略，R3 使用独立适配器，Mini 默认行为不变。

### 阶段 1 · 三个优先问题

| 问题 | 配对实验 | 决策依据 |
|---|---|---|
| 能否低成本保留权威约束 | full 原文、state 独立状态加摘要、mask 独立状态加事件头、recover 独立状态加可查快照。仅在两个 8K 易错点复测 incremental | 更新和工具同文只有来源不同。另测撤销、过期重放及生产代号位置。币种和代号都对才通过。显式事件协议无法代表自由文本意图识别 |
| 何时值得压缩已被复用的历史 | 8K 和 32K 各用同份历史，追加 1、3、6 次收据确认再交付。上述四臂加 cache_aware | 比较同等交付质量下，主请求节省能否覆盖摘要与回查。首轮和后续缓存分列，试次内会话标记固定，跨试次更换，不能保证首轮冷缓存 |
| 文件多大、例外多少时值得精简 | 源码和日志比较 full、preview、indexed。订单比较整行回查 project、单字段 field、直接附带例外字段 inline 和 full。在边界档加 adaptive | 同步检查首次交付、累计输入、漏项、补查、总费用与耗时。adaptive 对不超过 3072 个计数单位的文件全文交付，更大文件分别用源码索引、日志预览和订单 inline。阈值待验证 |

`cache_aware` 先发两轮原文，再依据第二轮实测输入与命中、配置单价和剩余确认次数决策一次。保留成本按当前命中情况延续估计。压缩按原输入、每块额外 512 输入和 768 输出、每个剩余主请求 1024 输入估计，缺命中或价格则保留。最终交付预计两次请求。这里已知剩余阶段数，属于受控实验。对照 `reuse_curve` 中双方均通过的观测点及无折扣重算，检查预测是否划算，不能推断通用回本轮数。

设计参考 [MiniMax Code](research-survey.md#minimax-code) 的大结果外置与合并调用、[Claude Code](research-survey.md#claude-code) 的回查与上下文压缩、[Codex](research-survey.md#codex) 的工具循环与预算控制。具体字段、阈值和触发规则是本项目的实验选择。

### 阶段 2 · 有限迁移

- repo 在虚拟目录中用服务名区分启用与停用的同名插件，再沿导入找到配置。比较普通遍历及清单与附加路径过滤。首次写入前必须收到入口、生效客户端和配置的原文。验收定位或双文件修改，未执行外部仓库测试。
- joint 用 16K 历史加 16K 订单测状态和字段回查的交互。四臂有效且均通过后再解释 `state_field − state − field + full`。batch 比较普通读取、自选和仅提供列表读取，另记同轮多读与实际批量调用。各工具仍顺序执行。
- R3 仍为合成开发集。先复测胜负反转及失败点，再用独立材料验证，暂不更换默认策略。

## 历史资料

[原 M01–M20 计划](https://github.com/JadeeJacson/token-efficiency-agent/blob/e5ea4b301522ba7e95026bd46ecbe5ef267d6ccb/docs/research-plan.md) · [旧编号对照与备选方向](https://github.com/JadeeJacson/token-efficiency-agent/blob/0a7a0e44e17f02f7960a2349a2775178aa2e9d75/docs/research-plan.md#旧编号索引) · [M05 协议](m05-evaluation-v1.md) · [先导记录](../eval-runs/m05-v1-live-pilot-20261216/) · [V2 校准](evaluation-v2-design.md)
