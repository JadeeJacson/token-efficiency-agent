# 主流 Agent 如何控制整次任务的成本

第一阶段调研 · 2026-12-16 · [研究计划与取舍](research-plan.md) · [如何验证](evaluation-protocol.md)

**先问钱花在哪一轮。** 查找工具需要额外一轮请求吗？模型会把相同内容读几次？历史缩短后，是否要重新找回约束？程序接手了计算，最后谁确认文件确实更新了？这些问题决定了哪些技术值得一起研究。

[R6 / R7 专项复查](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/docs/r6-r7-research.md) · 2026-12-18 · 九篇笔记、外部源码、两组离线反例和记忆评测建议

## 按问题选择阅读入口

| 想弄清什么 | 建议先读 | 接着看 |
|---|---|---|
| 进入模型的内容有哪些，何时加载 | [Claude Code 上下文说明](https://code.claude.com/docs/en/context-window) | [Qwen Code 常驻成本](https://qwenlm.github.io/qwen-code-docs/en/users/features/context-cost/)，核对无工具任务也会支付的输入 |
| 为什么缩短消息有时反而更贵 | [Codex 的一次完整循环](https://openai.com/index/unrolling-the-codex-agent-loop/) | [MiniMax Code 技术报告 §3.2–3.5](https://arxiv.org/html/2612.13801v1)，比较请求次数、缓存和压缩 |
| 怎样让大量中间结果不经过模型 | [MiniMax Code §3.3](https://arxiv.org/html/2612.13801v1) | [Anthropic 程序化工具调用](https://www.anthropic.com/engineering/advanced-tool-use)，再读 [MiniMax 的超长返回处理](https://github.com/MiniMax-AI/minimax-code/blob/787f87af8420e55fb7f3c51e254db696e6eb3ab2/packages/harness/src/agent-host/execution/ptc/return-spill.ts) |
| 交付正确与过程看似合理如何区分 | [Anthropic 的 Agent 评测实践](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents) | [τ-bench 的终态与重复可靠性](https://arxiv.org/abs/2406.12045)，对照本仓库的失败样本 |

**证据范围。** 产品文档用来确认公开行为和可配置项，官方工程文章说明作者披露的设计，源码链接固定到查阅时的提交，只表明该实现路径存在。论文数字附带原实验条件。下文的迁移判断是本项目的选型建议。本轮没有在本仓库复现外部产品或复跑论文。在线文档会变化，实际立项时还应记录运行版本、模型、提供方和生效配置。

## Claude Code

优先读产品技术文档。它能直接回答哪些信息始终可见、哪些动作由用户控制、出现什么异常以及如何观察。涉及底层排序算法、内部提示和实现阈值时，仅采用官方明确披露的内容。

| 公开行为与出处 | 对本项目的启发 | 必须保留的反例 |
|---|---|---|
| [工作原理](https://code.claude.com/docs/en/how-claude-code-works) 与 [MCP](https://code.claude.com/docs/en/mcp) 说明按需发现工具。默认延迟的 MCP 工具仍留下名称与服务说明。Skills 也可先提供简述，用到时再加载正文 | 分开测目录、完整定义、搜索结果和首次有效调用。常用小工具可以常驻 | 工具很少、名称相近或中文需求对英文描述时，发现步骤可能增加请求或漏选 |
| [成本指南](https://code.claude.com/docs/en/costs) 展示可选的测试输出过滤钩子，并说明思考档位的成本取舍 | 测试结果可优先返回失败摘要和原始记录位置。固定模型与思考档，避免同时改变两项 | 末尾只有汇总，首个错误出现在前面。文档里的过滤示例不能当成默认策略 |
| [上下文管理](https://code.claude.com/docs/en/how-claude-code-works) 提到自动压缩可能遗漏早期细节，单次超大返回还可能使上下文反复填满。[记忆说明](https://code.claude.com/docs/en/memory) 区分项目指令、路径规则与自动记忆 | 将有效约束、可重建的工具输出、跨会话事实分开保存。压缩后检查约束是否仍有效 | 用户撤销旧要求、切换目录或更新规则后，旧内容不能继续生效 |
| [子 Agent](https://code.claude.com/docs/en/sub-agents) 有独立上下文、工具范围和自己的请求，主对话可只接收摘要 | 让只读探索返回结论与位置，按父子总费用核算 | 父任务必须重读原文才能验收，或两个子任务反复读取同一材料 |
| [权限模式](https://code.claude.com/docs/en/permissions) 与 [钩子生命周期](https://code.claude.com/docs/en/hooks) 区分计划、调用前后、失败和停止 | 把动作是否允许、动作是否执行、产物是否达标作为三个独立事件 | 一次拒绝不等于实际发生了禁止变化。正常停止也可能没有产物 |

**需要分清的两件事。** [Anthropic 工具设计指南](https://www.anthropic.com/engineering/writing-tools-for-agents) 介绍详细与精简两种返回格式，[Claude 平台的程序化工具调用](https://www.anthropic.com/engineering/advanced-tool-use) 允许程序协调调用、处理结果。二者都值得作为候选，但不能据此认定 Claude Code 对所有工具都默认采用这两种机制。

## Codex

沿着[官方循环解析](https://openai.com/index/unrolling-the-codex-agent-loop/)阅读一次模型请求。新输入尽量复用上一轮前缀，工具目录、配置或早期消息变化都可能改变缓存。文章也介绍了服务端压缩。下面的本地源码与平台能力分开记录。

| 固定源码或说明 | 可核对的实现 | 迁移判断 |
|---|---|---|
| [工具搜索处理器](https://github.com/openai/codex/blob/b0e2a7c8fc160e6bd1fead67665ae899b671854f/codex-rs/core/src/tools/handlers/tool_search.rs) | 搜索索引使用 BM25，存在延迟构建和复用路径 | 分开测首次建索引、召回、参数正确性与端到端完成。跨语言工具名须单列 |
| [输出预算](https://github.com/openai/codex/blob/b0e2a7c8fc160e6bd1fead67665ae899b671854f/codex-rs/utils/output-truncation/src/lib.rs) 与 [补丁入口](https://github.com/openai/codex/blob/b0e2a7c8fc160e6bd1fead67665ae899b671854f/codex-rs/apply-patch/src/lib.rs) | 输出有字节和 Token 两种预算路径，补丁也有独立解析与执行入口 | 截断用于限制极端返回。局部更新要查目标变化、无关差异、冲突和失败重试。不能把字节直接当 Token |
| [本地压缩](https://github.com/openai/codex/blob/b0e2a7c8fc160e6bd1fead67665ae899b671854f/codex-rs/core/src/compact.rs) | 可追踪自动压缩、用户消息选择、摘要和历史重建 | 预算内保留用户约束可做本地对照。服务端压缩条目无法直接等价成一段文本摘要 |
| [子任务处理器](https://github.com/openai/codex/blob/b0e2a7c8fc160e6bd1fead67665ae899b671854f/codex-rs/core/src/tools/handlers/multi_agents.rs) 与 [使用指南](https://developers.openai.com/codex/subagents/) | 具备发起、等待、恢复、关闭等动作。官方建议优先考虑可并行的只读工作 | 报告关键路径延迟和总请求。多个任务都写同一文件时，协调成本必须进入验收 |
| [运行环境设计](https://openai.com/index/inside-the-codex-sandbox/) | 权限配置描述工作区与运行范围 | 在无害隔离夹具中检查允许变化与禁止变化。不能默认不同工具具有相同执行边界 |

源码基准为 `openai/codex@b0e2a7c`。[OpenAI API 工具搜索](https://developers.openai.com/api/docs/guides/tools-tool-search/) 是另一个接口层，可用于比较客户端和服务端发现的可观测性。不能把 API 的所有可选能力算成上述 CLI 的默认配置。

## MiniMax Code

这份资料对本项目特别有用，因为同一份[技术报告 v1，2026-12-08](https://arxiv.org/abs/2612.13801)给出了机制、过程代价以及未能证明质量达标的结果。建议先看[正文 §3、§8.2 和附录 B](https://arxiv.org/html/2612.13801v1)，再看下表的具体路径。

| 机制 | 公开实现与研究依据 | 应学什么 |
|---|---|---|
| 工具目录和搜索 | [配置](https://github.com/MiniMax-AI/minimax-code/blob/787f87af8420e55fb7f3c51e254db696e6eb3ab2/packages/config/src/mcp-tool-search-config.ts) 和 [搜索工具](https://github.com/MiniMax-AI/minimax-code/blob/787f87af8420e55fb7f3c51e254db696e6eb3ab2/packages/agent-tools/src/mcp-disclosure/tool-search.ts) 有目录、预算与调用方式的配置。报告 §3.2 描述高频核心工具常驻、扩展工具成组延迟、按服务列目录 | 对比只给搜索入口和提供可浏览目录。测中文需求、英文参数、精确名称、无须工具四种情况 |
| 前缀维护 | 报告 §3.4 在压缩窗口内保持目录稳定，变更用后续消息通知。[PTC 前缀指纹](https://github.com/MiniMax-AI/minimax-code/blob/787f87af8420e55fb7f3c51e254db696e6eb3ab2/packages/harness/src/agent-host/runner/observability/ptc-prefix-fingerprint.ts) 比较提示、工具及声明的变化 | 记录请求前缀为何变化。指纹只能定位变化，命中与费用仍取提供方实际用量 |
| 大结果处理 | [MCP 历史外置](https://github.com/MiniMax-AI/minimax-code/blob/787f87af8420e55fb7f3c51e254db696e6eb3ab2/packages/harness/src/agent-host/execution/mcp-tool-result-history-externalizer.ts) 在后置钩子获得原始结果后，将过大的历史详情换成可恢复引用。[程序返回外置](https://github.com/MiniMax-AI/minimax-code/blob/787f87af8420e55fb7f3c51e254db696e6eb3ab2/packages/harness/src/agent-host/execution/ptc/return-spill.ts) 保存超长返回，允许取回 | 分别观察原始返回、模型首次所见和后续历史。只看到历史引用，不足以断言首轮节省。取回应避免重新执行已产生副作用的动作 |
| 程序化工具调用 PTC | §3.3 的程序可组合读取并过滤中间数据，再向模型返回所需部分 | 第一轮先验证合并独立读取的价值。批量接口、程序执行和模型自动生成代码是三个不同的复杂度层级 |
| 压缩与交接 | [公开配置说明](https://github.com/MiniMax-AI/minimax-code/blob/787f87af8420e55fb7f3c51e254db696e6eb3ab2/docs/tui-capabilities.md) 提供压缩触发上界。§3.5、§4.1 描述协调者保留约束、工作任务独立执行并回传结构化结果 | 把仍有效的约束与可丢弃的中间记录分开，核对目标、状态、证据和产物路径。后台压缩也计费 |

MiniMax Code 源码固定于 `MiniMax-AI/minimax-code@787f87a`。另一个项目 [Mini-Agent 的 _summarize_messages](https://github.com/MiniMax-AI/Mini-Agent/blob/d76a4f6389688cabda39c224a6cdfa274215d47c/mini_agent/agent.py) 保留用户消息、按用户轮次概括执行过程，可作更小的教学对照。它与 MiniMax Code 是不同的代码库。

### 两个能改变选型的实验

- **工具发现会引入额外工作。** 报告 §3.2 表 3 在 M4 检查点、162 个工具的双语任务上，延迟加载后平均请求数从 13.3 升至 16.8，输入量却从约 101.6 万降至 54.5 万 Token。原文用特定权重估算费用。这里值得借鉴的是同时测目录大小与新增轮数。不能把该结果外推到只有几个文件工具的 Mini。
- **费用下降也可能无法支持采用。** §3.3 表 4 在 63 道 GDPval 任务上每题运行三次。程序化调用降低约 44% Token，平均评分从 81.9 降至 80.2。评分差区间跨零，且没有事先规定非劣容差。作者保留超时和提前终止的样本。我们也应保留失败成本，不在事后放宽质量要求。

两项结果均来自厂商报告。§8.2 还区分实际测量和代理估算。人工注意力若只有消息长度或模拟用户次数，就报告对应的代理指标，不换算成已经节省的人时。

## 其他实践如何改变方案选择

### 任务与验收

| 来源 | 借鉴 | 局限与决定 |
|---|---|---|
| [Anthropic 评测工程](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents) | 轨迹解释过程，环境终态决定是否交付。能力集探索新问题，回归集保护已掌握的行为 | 把文件漏写、内容错误、流程违规分开。不强求唯一工具顺序，除非任务明确要求 |
| [τ-bench](https://arxiv.org/abs/2406.12045) | 在多轮交互结束后比对状态，用重复试验检查可靠性 | 想要稳定成功时关注多次均成功，不能用多次中至少成功一次代替。用户模拟器的成本和波动另列 |
| [SWE-bench](https://www.swebench.com/) 与 [Terminal-Bench](https://www.tbench.ai/) | 分别借鉴真实仓库问题和终端任务，记录环境、完成率、费用和 Token | 只迁移能在当前环境解释和独立判分的任务。改写过的题不宣称官方成绩。先用真实工作样本检验价值，再决定是否接完整基准 |

### 工具与证据

- [Cursor 动态上下文发现](https://cursor.com/blog/dynamic-context-discovery) 对过长的命令或 MCP 输出保存原文，允许先看末尾再按需查看。它还讨论历史文件与 MCP 工具发现。文章中的工具定义实验与长输出取回是两件事，不能用前者的百分比证明后者省钱。[Gemini CLI 发布记录](https://geminicli.com/docs/changelogs/) 也曾把截断并保留完整输出列为实验选项，这仅证明该版本提供过这种能力。
- [Aider 编辑格式](https://aider.chat/docs/more/edit-formats.html) 比较整文件、差异片段等表示。[SWE-agent 论文](https://arxiv.org/abs/2405.15793) 研究针对模型设计的计算机接口。可优先比较一次小改动的生成量、精确定位和错误反馈。若局部修改经常因重复段落失败，完整重写仍可能更合适。
- [Anthropic 检索研究](https://www.anthropic.com/engineering/contextual-retrieval) 讨论关键词与向量结合，以及在索引前为片段补充上下文。从工具目录找能力、从语料找资料和在已取得的结果中定位证据，需要分别评估。只有多文档语料确实存在召回瓶颈时才引入索引和重排，并计入构建及更新成本。单文件精确编号先用字面查找。

### 上下文与状态

- [Qwen Code 常驻成本](https://qwenlm.github.io/qwen-code-docs/en/users/features/context-cost/) 从一次不调用工具的请求观察固定开销，并说明按项估计可能与 API 总量不一致。[阿里云百炼缓存说明](https://help.aliyun.com/zh/model-studio/context-cache) 指出隐式缓存依赖公共前缀，具备命中条件也不保证命中。建议同时记录固定输入、缓存读写、未命中量和对应价格，模型名不能替代实际端点和用量。
- [Google ADK](https://google.github.io/adk-docs/context/compaction/) 的压缩配置允许设置间隔与重叠区间，适合研究何时摘要、保留多少近期原文。[JetBrains Research](https://blog.jetbrains.com/research/2025/12/efficient-context-management/) 在 SWE-bench Verified 的若干配置下发现，隐藏旧观察可与模型摘要竞争。前者支持配置设计，后者提醒我们保留低成本挑战者。隐藏旧观察与首次截断新结果发生在不同时间，不能互相替代。
- [LangGraph 持久化](https://docs.langchain.com/oss/python/langgraph/durable-execution) 分开管理线程内检查点与跨线程存储。对于恢复，检查已执行动作是否重复。对于长期记忆，检查事实是否仍有效、是否属于当前项目。若没有跨会话需求，先解决单次会话状态一致性。

### 决策与执行

- [Anthropic 程序化工具调用](https://www.anthropic.com/engineering/advanced-tool-use) 与 MiniMax Code 都展示了将多次调用和中间处理移到程序内的路线。先比较模型往返次数、输出量与失败恢复，再决定是否承担通用代码执行的复杂度。几条彼此依赖的操作未必能合并。
- [Qwen Code 子 Agent](https://qwenlm.github.io/qwen-code-docs/en/users/features/sub-agents/)、[Claude Code](https://code.claude.com/docs/en/sub-agents) 与 [Codex](https://developers.openai.com/codex/subagents/) 都给出任务委派的接口。先把独立只读探索与最终写入分开。若工作量小、信息依赖密集或验收者需重做一遍，保留单 Agent。
- [Claude Code 成本说明](https://code.claude.com/docs/en/costs) 与 [MiniMax Code 技术报告 §3.5](https://arxiv.org/html/2612.13801v1) 分别提供思考档和不同角色模型选择的参考。先固定模型比较工作方式，再单独改变推理投入。规划是否有帮助，取决于它是否减少漏项与返工，需计入生成、更新和核对计划的成本。

## 回到本仓库

### 已有实现与外部方案的距离

| 现有入口 | 核对结果 | 研究前要分清的差别 |
|---|---|---|
| [lab/runtime.py](../lab/runtime.py) 与 [lab/options.py](../lab/options.py) | 延迟模式先暴露 discover，找到工具后执行 register。已有关键词和稀疏向量路线 | 动态注册可能改变请求的工具定义。要比较目录稳定性，需先观察实际请求。现有 vector 采用词项权重，不能标成神经向量检索 |
| [agent/delivery.py](../agent/delivery.py) 与 [agent/session.py](../agent/session.py) | 第三阶段将 ResultStore 提取为共享实现，按一次运行或实验尝试保存原始结果。会话保存交付文本，恢复时不重新执行工具 | 暂存引用不保证跨进程恢复。分别检查首次交付、后续请求及恢复后可访问内容 |
| [lab/paired.py](../lab/paired.py) 与 [配对实验](evaluation.md) | 已有两因素四组合和输入难度配对。例如 settlement 将版本选择和相邻条款取回分开 | 设计可以复用。固定脚本成功只说明某条路径可行，模型仍可能主动补读或漏调工具 |
| [evals/engine.py](../evals/engine.py) 与 [evals/tasks.py](../evals/tasks.py) | 运行器保存轨迹和产物，区分主模型、摘要和子任务用量，由 assess 核对任务 | 先对齐付费请求和终态，再比较策略。若只测主线程，可能把开销转移当成节省 |
| [模型实验手册](evaluation.md) | 已有思考档、辅助模型与前缀顺序的实验入口 | 单轮决策实验不能直接代替完整工具循环。仅在任务与协议可比时跨模型复核 |

### 一条本地反例

[旧先导试跑](https://github.com/JadeeJacson/token-efficiency-agent/tree/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/eval-runs/m05-v1-live-pilot-20261216)使用 qwen3.8-flash，6 道开发题、每组各一次。存档记录工作区为 `892065f…+dirty`。以下是报告中的观测和按配置价表折算的费用，不作正式推断。

| 组 | 严格通过 | 模型请求 | 总 Token | 估算费用 |
|---|---:|---:|---:|---:|
| [全量](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/eval-runs/m05-v1-live-pilot-20261216/full/report.json) | 6/6 | 21 | 57,502 | 0.03240 元 |
| [简单截断](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/eval-runs/m05-v1-live-pilot-20261216/truncate/report.json) | 2/6 | 34 | 64,484 | 0.03828 元 |
| [搜索加兜底](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/eval-runs/m05-v1-live-pilot-20261216/hybrid/report.json) | 5/6 | 27 | 56,622 | 0.03574 元 |

[语义转述题的轨迹](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/eval-runs/m05-v1-live-pilot-20261216/hybrid/traces/2026-12-16_033336_c251445125.jsonl)中，第一次搜索已返回事故编号，模型又取回全文，最后只在回复中给出答案。[产物记录](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/eval-runs/m05-v1-live-pilot-20261216/hybrid/outcomes/2026-12-16_033336_c251445125.json)显示没有写文件。另有 read 工具说明允许分页、实验策略拒绝分页的冲突。[第三阶段](runtime-architecture.md)已修正该配置的工具声明，旧试跑不重判。这个样本支持分开测证据、决策与交付，无法证明哪一种策略普遍更优。

## 调研结论

最值得研究的差异可以归结为三个问题。**哪些信息需要进入模型？进入后反复支付多少次？哪些步骤可以交给程序完成？** 先用最终产物和实际用量判断，再用轨迹定位原因。跨产品资料提供设计选项，不做厂商排名。具体优先级、停做项和组合验证见[第二阶段研究计划](research-plan.md)。
