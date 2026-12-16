# Agent 研究计划

[厂商调研](research-survey.md) · [运行架构](runtime-architecture.md) · [共同设计规范](evaluation-protocol.md) · [实验记录模板](experiment-template.md)

**目标是降低交付合格任务的总成本。** 先验收产物、权限与副作用，再比较整次任务的调用、费用与延迟。当前已完成调研和运行时适配。下面的课题处于方案讨论阶段，尚未确定题量、预算或默认策略。

## 四个模块怎样配合

| 模块 | 负责的决策 | 先研究的取舍 | 优先参考 |
|---|---|---|---|
| **任务与验收** | 什么算交付成功，哪些操作被允许，如何复核费用 | 先定义工作区终态、禁止变化及失败分类，再校验轨迹能否解释终态 | [Anthropic 评测、τ-bench、SWE-bench](research-survey.md#任务与验收)、[Claude Code](research-survey.md#claude-code)、[Codex](research-survey.md#codex) |
| **工具与证据** | 模型如何找到工具、取得足够证据并准确修改目标 | 常用工具常驻与扩展工具按需发现，结果按类型精简并允许回查 | [Claude Code](research-survey.md#claude-code)、[Codex](research-survey.md#codex)、[MiniMax Code](research-survey.md#minimax-code)、[Cursor 与 Aider](research-survey.md#工具与证据) |
| **上下文与状态** | 哪些内容反复发送，哪些可移出，什么时候恢复 | 稳定前缀、可恢复的旧观察、独立保存有效约束，区分会话恢复与长期记忆 | [MiniMax Code](research-survey.md#minimax-code)、[Codex](research-survey.md#codex)、[Claude Code](research-survey.md#claude-code)、[Qwen Code 与 Google ADK](research-survey.md#上下文与状态) |
| **决策与执行** | 哪些工作交给模型，哪些可以合并，什么时候停 | 单体逐步调用、批量处理互相独立的读取、必要时委派有边界的子任务 | [MiniMax Code](research-survey.md#minimax-code)、[Claude Code](research-survey.md#claude-code)、[Codex](research-survey.md#codex)、[Anthropic 工具编排](research-survey.md#决策与执行) |

## 候选课题：批量核对记录并更新交付物

**一次请求能取得多少份独立资料？每份资料需要多少字段？** 这两项改动都可能减少后续上下文，也可能因为过度读取或反复回查增加成本。

例如，核对多家供应商的订单，按最新有效版本写出对账文件。普通订单有编号、版本、状态和金额即可核对。带调整标记的订单还要看原始条款。保留旧版本与作废行，由模型选择版本和计算金额。用独立计算的文件终态检查漏项、错额及无关改动。

| 组别 | 如何取资料 | 首次返回 | 要回答的问题 |
|---|---|---|---|
| 对照 | 普通 read，可同轮多次调用 | 完整记录 | 模型已经能自行合并多少次读取 |
| A | 增加显式批量读取 | 完整记录 | 把多个路径放进一次调用能省多少请求或参数 |
| B | 普通 read，可同轮多次调用 | 固定字段与原文引用 | 减少输入后，补读代价会不会抵消收益 |
| A+B | 增加显式批量读取 | 同一套字段与引用 | 两种改动会相互加强，还是收益重叠 |

### A 如何合并独立读取

建议增加 `read_many(paths)`。只接受模型已知、相互独立的输入，逐项鉴权、按原序返回路径与状态，缺失或失败单列，允许重试失败项。禁止批量写入和自动解题。若先读清单才能得知路径，所有组都先读清单。

[现有循环](../agent/loop.py)已能处理同一回复里的多个工具调用。保留该能力，记录每轮读取的不同文件数、调用数、请求轮数与参数长度。减少工具次数未必减少模型请求。第一版保持顺序执行，避免把并发提速混入结论。

### B 如何精简记录

建议对一种有明确结构的输入做固定字段投影。按公开数据格式预先规定字段，保留所有记录的稳定编号、版本、状态、金额、调整标记和来源。隐藏长备注、明细等可恢复内容，不按答案挑行，不提前筛出正确版本。结构无法解析时回退原文并记录原因。

用任务内快照按记录取回原始详情。批量组和单读组使用同一投影与取回规则。当前 [ResultStore](../agent/delivery.py) 可复用，`preview_ref` 只按字符预览，尚缺字段解析和按记录回查。现有[判分器](../evals/engine.py)也要支持一条批量动作对应多个来源，分别核对交付状态和下一次请求回执。

### 先验证哪些反例

| 输入 | 要查的失败 |
|---|---|
| 单份短记录 | 新工具定义与引用比节约的正文更长 |
| 多份独立长记录 | 已有同轮调用就能完成，批量接口没有额外收益 |
| 少量或大量例外 | 详情补读逐渐吃掉节约，漏查导致交付错误 |
| 路径依赖、部分失败或旧版本作废 | 提前读取无关资料、整批重试、错误复活失效记录 |

先用离线脚本校验授权、来源、回查和独立判分。再用同题开发样本观察真实选择。四组保持相同模型、任务、权限、总预算与写入规则，确保完整记录能装入对照上下文。记录额外工具定义开销。比较的是实际可用的整套接口，不能把差异全归给某个内部算法。

成本交互量为 `成本(A+B) − 成本(A) − 成本(B) + 成本(对照)`。对同题重复先求均值，再按任务配对。负值表示联合节约超过各自节约之和。另报质量差、未缓存输入、补读、失败成本和延迟。质量容差与停止条件须事前确定。开发集每轮只调整一项，冻结后用新来源复核。

### 参考依据与后续方向

- [MiniMax Code](research-survey.md#minimax-code) 的程序化调用与大结果外置启发了 A、B。先验证有限的独立读取合并，暂不引入任意代码执行。
- [Claude Code 技术文档与 Anthropic 工具设计指南](research-survey.md#claude-code)用于分析输出过滤、详细和精简返回的取舍。[Codex](research-survey.md#codex)用于核对循环、输出预算和前缀成本。这些是本地设计参考，四组均为项目提案。
- 后续候选包括大工具目录与前缀稳定性、旧观察处理与子任务隔离。纯头尾截断、固定分页和搜索次数留作离线诊断。真实瓶颈出现后再决定是否立项。

## 历史资料

[原 M01–M20 计划](https://github.com/JadeeJacson/token-efficiency-agent/blob/e5ea4b301522ba7e95026bd46ecbe5ef267d6ccb/docs/research-plan.md) · [旧编号对照与备选方向](https://github.com/JadeeJacson/token-efficiency-agent/blob/0a7a0e44e17f02f7960a2349a2775178aa2e9d75/docs/research-plan.md#旧编号索引) · [M05 协议](m05-evaluation-v1.md) · [先导记录](../eval-runs/m05-v1-live-pilot-20261216/) · [V2 校准](evaluation-v2-design.md)
