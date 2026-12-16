# 运行链路与策略接口

2026-12-16 · [调研证据](research-survey.md) · [四模块计划](research-plan.md) · [评测规范](evaluation-protocol.md)

**工程决定**　保留一个 Agent 主循环，把两种环境都需要的结果交付代码提到 [agent/delivery.py](../agent/delivery.py)。真实工具和 Lab 各自处理工作区、权限和预算。评测独立检查实际请求与最终文件。先贯通一条可回查的读取路径，其他能力按明确的任务需求接入。

默认 Mini 沿用原来的工具与输出。显式开启 `preview_ref` 时，超长读取先保存本次读取的原始结果，再交付预览，模型可以用 `fetch` 回查。本次用它验证工程链路。新策略的取舍与反例见[研究计划](research-plan.md)。

## 1. 跟着一次写入走完整条调用链

| 入口 | 装配路径 | 运行时边界 |
|---|---|---|
| 交互终端 | [main.build_agent](../main.py) → [presets.workspace](../agent/presets.py) → [Agent.run](../agent/loop.py) | 本机目录，Mini 或 Control。沿用原有用户确认与取消机制 |
| 文件评测 | [evals.run](../evals/run.py) → [run_trial 和 workspace](../evals/engine.py) → Agent | 每题创建临时目录，FixturePolicy 限制输入修改，使用真实 ReadTool 和 WriteTool，无 shell |
| 实验矩阵 | [evals.matrix](../evals/matrix.py) → run_trial → [Experiment](../lab/runtime.py) → Agent.run | 每题独立内存工作区。Experiment 覆盖消息组装和工具执行，保留故障注入、累计预算与多阶段状态 |

多轮调用中，`Agent._run` 先构造消息和工具定义，再调用模型。`_run_tools` 顺序处理同一回复中的各个调用。`_execute` 判断工具、权限和参数，执行后交付观察，`Session.log_tool` 写入会话。下一轮组装可能再次改写观察。文件任务结束后，`run_trial` 检查动作、日志及文件差异，`assess` 逐项判分，`save_report` 保存结果。单轮函数预测另行收集参数，不执行这些工具。

```mermaid
flowchart TD
    A["模型发出读取请求"] --> B{"工具可用且有权限"}
    B -->|否| C["拒绝或错误观察"]
    B -->|是| D["适配器读取本页"]
    D --> E{"需要可恢复预览"}
    E -->|是| F["保存原始页并生成引用"]
    E -->|否| G["按单次规则交付"]
    F --> G
    G --> H["经过累计预算后写入会话"]
    C --> H
    H --> I{"下次请求保留观察"}
    I -->|否| J["无原文回执"]
    I -->|是| K["记录回执并继续决策"]
    K -->|需要详情| L["按引用取回快照"]
    L --> H
    K -->|开始写入| M["检查读写时序和最终产物"]
```

## 2. 策略接口、依赖与寿命

`ResultPolicy.deliver(ToolResult(text, source), store) -> Delivery(text, metrics)` 是本次实现的共享接口。它接收已获准读取的结果、来源、不可变参数和本次存储。策略没有题目金标、判分器、文件系统权限或模型客户端。交付动作可以写入存储，随后由适配器把返回的文本和事件分别送往会话和日志。

| 组件 | 接收和返回 | 持有者与寿命 |
|---|---|---|
| `ToolResult` | 已格式化的工具文本和来源。真实 read 包含行号和页脚 | 单次调用 |
| `ResultPolicy` | 交付方式、字符上限、截断参数与历史预览兼容项 | 按 Agent 或实验配置构造，跨调用无可变计数 |
| `Delivery` | 交付文本、原文保留量、协议开销、引用等 | 单次结果，由适配器记录最终预算处理 |
| `ResultStore` | put 保存快照，fetch 按字符取页。note_read 只标记来自 read 的数据范围 | 真实工具按 run 隔离，Lab 按 trial 隔离。摘要引用、检索结果不能自动充当原文件读取 |
| `ToolContext` | 工作目录、确认回调、输出预算，按调用复制。启用时向 read 和 fetch 注入策略与存储 | 适配器单次调用。旧工具继续返回字符串 |
| `evidence` 与 `assess` | 运行后读取事件、动作、文件差异及验收条件，返回可复核的步骤和判分项 | 评测层持有。交互 Agent 不依赖 lab 或 evals |

## 3. 两个适配器的差异

| 条件 | 真实工具与文件评测 | Lab |
|---|---|---|
| 开关 | `--read-delivery preview_ref --output-chars 256`，默认 legacy | [Options](../lab/options.py) 的 result、limit、delivery_cap 等，保留旧配置 |
| 原始范围 | read 从第 1 行算起，默认最多 2,000 行，申请上限 5,000 行。引用仅覆盖请求取得的那一页 | 内存文本按实验配置生成，普通 read 默认最多 5,000 行，启用累计守卫的组不允许传分页参数 |
| 取回 | `fetch(path, offset)` 的 path 是不透明引用，offset 从 0 开始按字符计，含行号。不会重新打开文件或重复执行工具 | 预览路径使用共享存储。旧 file 直接返回切片。搜索、兜底次数和累计预算仍在 Lab |
| 预算 | 可恢复模式至少 192 字符，为引用、分页头和正文留空间。预览和取回均计说明。legacy 继续按正文上限并额外插入标记 | 原实验的比例、统一首包预留、标记及累计预算口径保留。小预算不能假定与真实路径等价 |
| 引用 | run_id 隔离。正常返回、取消和异常退出都会释放。下一次用户输入或重启后只能重新读取，内容可能已变化 | 旧引用名只在本次 trial 内有意义，同一 trial 的多个阶段可以共享 |
| 保护范围 | 只给 read 增加可恢复交付。grep、bash 和写入未开启。磁盘会话仍可能含已交付明文 | 工具白名单、模拟故障、输入及授权路径由实验环境管理 |

内存快照目前没有单独的累计容量或淘汰规则。超大文件、并行任务与跨进程恢复需要单独验证资源上限、清理和失效通知。两边的提示、工具定义、页脚、引用长度与预算规则都会影响模型行为。对比策略时固定环境，跨环境回归只检查机制。

## 4. 怎样从轨迹判断一次读取是否有效

| 问题 | 查看哪里 | 可以支持的结论 |
|---|---|---|
| 机制是否触发 | start 的 limits 和 tools、policy、result_policy 的 mode、ref、original_chars、retained_chars、metadata_chars | 工具生成多少，预览保留多少，花了多少附加字符 |
| 最终交付多少 | tool 的 status、chars、工具消息，Lab 的 guard 与 accounted_chars | 实际写进会话多少。累计上限可能再次缩短内容 |
| 取回了什么 | recovery 的 ref、found、offset、returned_chars、source、read_data | 引用存在与取回正文分开。只有可核对来源的 read 快照才可提供读取证据 |
| 请求是否保留 | 成功 model 的 request.prior_observations、tool_messages 和 schema_chars | 上批每个位置保留完整交付文本则记调用 ID，裁掉或改写则无回执。允许在末尾追加提示 |
| 是否交付成功 | outcome 中的 evidence、文件变化及 checks，报告中的主请求、摘要、子任务与用量 | 分开判断有过读取机会、文件内容正确、没有越权变化和实际费用 |

`trace_version=3` 使用新的请求回执。只有题目声明 `read_before_write` 才应用对应的过程规则。检查以首次成功写入或编辑为界，要求此前的 read 或来自该输入的 fetch 成功、包含数据，并在紧接的成功模型请求中保留观察。工具 ID 可以跨轮复用，关联还要检查批次及其位置。单次回复内并排读写、仅拿到引用、空页、错误、预算只留下标记、请求失败均不成立。搜索命中、摘要与子任务回答不能直接获得原文件读取分。

**回执只能证明请求里包含交付文本。** 例如 806 字符的测试输入把 TARGET 放在中间，预览保留两端。模型收到预览即可满足一般读取条件，但要确认中间的值还需核对恢复页或独立的产物检查。即使文件写对，也可能是猜中。需要验证特定事实时，应在任务验收中另行定义来源、值或字段要求。

旧轨迹保留原行号判定。已存 outcome 的复核继续使用原证据，缺少回执的旧轨迹无法补证。文件评测与 core 矩阵的默认判分版本为 `v1-process-2`，记录实现指纹。旧报告留在原目录，不和新口径合并统计。Token、缓存、重试和用量缺失沿用 [计量逻辑](../agent/metrics.py)，字符差不直接折算成费用。

## 5. 离线复核

```bash
python -m pytest -q tests/test_15_delivery.py
python -m pytest -q
python -m lab.meta
python -m evals.run --offline --out eval-runs/local/runtime-default
python -m evals.run --offline --read-delivery preview_ref --output-chars 256 --out eval-runs/local/runtime-preview
python -m evals.review eval-runs/local/runtime-preview --regrade
```

每次使用新目录。三道冒烟题很短，主要验证入口和报告。要看真正触发取回的例子，读 [test_middle_recovery](../tests/test_15_delivery.py)，再看 `test_removed_before_request`。前者检查中段恢复，后者用写对文件却没收到数据的反例检验判分。固定脚本不能衡量真实模型主动补读的概率。
