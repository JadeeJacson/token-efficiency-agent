# Agent 研究计划

[厂商调研](research-survey.md) · [运行架构](runtime-architecture.md) · [共同设计规范](evaluation-protocol.md) · [实验记录模板](experiment-template.md)

**目标是降低交付合格任务的总成本。** 先验收产物、权限与副作用，再比较整次任务的调用、费用与延迟。R2、R3 已提供可运行的开发实验。默认策略仍需实测决定。

## 四个模块怎样配合

| 模块 | 负责的决策 | 先研究的取舍 | 优先参考 |
|---|---|---|---|
| **任务与验收** | 什么算交付成功，哪些操作被允许，如何复核费用 | 先定义工作区终态、禁止变化及失败分类，再校验轨迹能否解释终态 | [Anthropic 评测、τ-bench、SWE-bench](research-survey.md#任务与验收)、[Claude Code](research-survey.md#claude-code)、[Codex](research-survey.md#codex) |
| **工具与证据** | 模型如何找到工具、取得足够证据并准确修改目标 | 常用工具常驻与扩展工具按需发现，结果按类型精简并允许回查 | [Claude Code](research-survey.md#claude-code)、[Codex](research-survey.md#codex)、[MiniMax Code](research-survey.md#minimax-code)、[Cursor 与 Aider](research-survey.md#工具与证据) |
| **上下文与状态** | 哪些内容反复发送，哪些可移出，什么时候恢复 | 稳定前缀、可恢复的旧观察、独立保存有效约束，区分会话恢复与长期记忆 | [MiniMax Code](research-survey.md#minimax-code)、[Codex](research-survey.md#codex)、[Claude Code](research-survey.md#claude-code)、[Qwen Code 与 Google ADK](research-survey.md#上下文与状态) |
| **决策与执行** | 哪些工作交给模型，哪些可以合并，什么时候停 | 单体逐步调用、批量处理互相独立的读取、必要时委派有边界的子任务 | [MiniMax Code](research-survey.md#minimax-code)、[Claude Code](research-survey.md#claude-code)、[Codex](research-survey.md#codex)、[Anthropic 工具编排](research-survey.md#决策与执行) |

## 当前实验 · scale-dev.1

[运行 R2 和 R3](pilot88-audit.md#4-r2-和-r3-运行) · [先导实测明细](../eval-runs/pilot88-dev2-live-r1-20261216/trials.csv) · [变体与生成器](../evals/scale/cases.py) · [策略适配](../evals/scale/runtime.py)

R1 有 383 次可判分模型试验，主模型单次输入峰值中位数为 782 Token，最大 5,435。M09.03、M09.04 有 7 次保住代号却写错币种。五订单题的投影首包缩短，补查后累计输入从 4,424 上升到 5,302 Token。相关 14 次提供批量工具的试验中模型没有选择它。以下实验分别检验这三个观察。原题、原分数和 Mini 默认行为保持不变。

### 阶段 0 · 先使结果可解释

任务按原始材料分档。同一输入共享题面、初始文件、验收和输出上限。十进制金额、版本、标记、代码、路径都从公开材料得出。判分核对文件终态、写入范围、禁止变化和正常结束。JSON 拒绝重复键、多余字段和类型混淆，源码逐字符比对。把证据进入写前请求、状态选对、交付通过分开。逐次保存出站消息、角色、工具返回、用量和账本。主请求、摘要、重试和失败都消耗预算。

### 阶段 1 · 三组假设

| 问题 | 配对与反例 | 观察与决策 |
|---|---|---|
| 约束交给摘要会丢失吗 | 同一段历史比较完整原文 full、Pilot 增量摘要 incremental、权威状态与旧观察分开保存 state。R3 补全量重建 rebuild 和带快照引用的 recover | 保留 code 同时正确更新或撤销 currency 才能通过。状态独立保存仍可能损失生产代号，取回原文也可能比直接发送更贵 |
| 少交付的正文能抵消补查吗 | 源码和日志用 full、预览加原文搜索 preview、类型索引加回查 indexed。订单用 full、整行回查 project、可单取 delta 的 field。R3 再测按公开 flagged 标记随首包交付 delta 的 inline | 分开看首次与累计输入、回查次数、费用、漏项及延迟。先改变备注规模，再固定规模改变例外比例。短文和高例外率都可能让 full 胜出 |
| 模型是否会主动合并读取 | full 允许同轮多个 read，choice 另提供 read_many，required 只提供列表读取。全部顺序执行 | 比较工具可用、实际调用、每批条数、同轮普通读取和模型请求数。required 可单项调用，单独检查真实合并程度。减少工具次数可能不减少请求 |

独立状态按显式事件协议处理，只有用户事件参与版本决议，撤销不回退。普通工具内容仍留在观察区。原 M09.04 缺少角色信息，只对该回归题识别既有的约束句。两类结果分开报告。历史均为预制记录，尚未验证自然多轮对话中的自由文本意图识别。源码索引按定义和赋值归类，日志按异常行提取。所有摘要、索引和投影只使用公开输入，原文取回使用每次试验独立的内存快照。

设计依据见[厂商调研](research-survey.md)。[MiniMax Code](research-survey.md#minimax-code) 启发大结果外置与调用合并，[Claude Code](research-survey.md#claude-code) 的文档用于设计回查、上下文压缩和工具结果过滤，[Codex](research-survey.md#codex) 用于核对循环、预算与可恢复上下文。具体触发、字段和分档均为本项目实验变量。

### 阶段 2 · 小范围迁移

- repo 在隔离的多层虚拟目录中从 main.py 跟随导入，先定位两个同包文件，再同时修改 TIMEOUT 与调用方上限。普通目录遍历对比附加路径索引。干扰模块复用文件名和实现，入口可直接透露路径，简单题是检查索引开销的负对照。只做终态验收，尚未执行外部仓库测试。
- joint 在同一题内同时维护有效币种、生产代号与订单。交互量为 state_field − state − field + full。四组均有有效观测才计算。先检查四组质量，再解释费用与请求变化。费用缺失保持空值。
- 暂缓子 Agent、并发提速与自动选择默认策略。保留 Pilot88 作为覆盖清单和回归入口。R2、R3 都是开发集，重复与扩档不能替代新的独立来源。进入正式验证前先冻结题目、策略、价格和质量容差。

## 历史资料

[原 M01–M20 计划](https://github.com/JadeeJacson/token-efficiency-agent/blob/e5ea4b301522ba7e95026bd46ecbe5ef267d6ccb/docs/research-plan.md) · [旧编号对照与备选方向](https://github.com/JadeeJacson/token-efficiency-agent/blob/0a7a0e44e17f02f7960a2349a2775178aa2e9d75/docs/research-plan.md#旧编号索引) · [M05 协议](m05-evaluation-v1.md) · [先导记录](../eval-runs/m05-v1-live-pilot-20261216/) · [V2 校准](evaluation-v2-design.md)
