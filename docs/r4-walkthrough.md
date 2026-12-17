# 从一次工具调用走到一条研究结论

[运行架构](runtime-architecture.md) · [阶段报告](r2-r4-report.md) · [公开表](../eval-runs/scale-r4-live-20261217/trials.csv) · [复算脚本](../analysis/r4_baseline.py)

建议先跟踪 case 101、seed 105，再换到 case 102 的同一种子。前者解释为什么需要文件终态，后者解释精简读取为什么既省钱又增加请求。

## 第一遍 · 跟着一个试次走

1. **确定题目和策略。** [r4/suite.py](../r4/suite.py) 的 instances 生成材料，plan 对照 catalog.csv 核实指纹。case 决定条件，seed 决定材料，repeat 是同一输入的重复，slot 是该轮执行位置。配对时看相同 task_id 和 repeat。题目和执行策略分别确定，不能用金标选择工具。
2. **装配运行。** [r4/__main__.py](../r4/__main__.py) 的 main 读取策略与配置，保存或核对 manifest 和 tasks。execute 按试次键寻找已完成行，设置主轮次上限，构造 Client、Pilot 和受控配置。live 会预占预算，offline 使用确定性脚本。两种模式的成绩分开。
3. **进入工作区。** [evals/engine.py](../evals/engine.py) 的 run_trial 管理工作区、会话、异常和判分。R4 走实验适配器，使用虚拟文件。构造 Pilot 时 [public_task](../evals/pilot/cases.py) 剔除输出、参考答案和分组元数据。实验适配器仍知道所属模块及执行臂。
4. **走主循环。** [Agent._run](../agent/loop.py) 每轮先检查取消，再构造 messages 和工具 schema，然后调用模型。没有工具请求时记录最终答复。有多个工具请求时由 _run_tools 顺序处理。一次模型回复可以带多个工具调用，工具次数与 API 次数不能互换。
5. **交付证据。** [R4 Pilot.render](../r4/runtime.py) 对 adaptive 读取已授权的文件并计数，选择全文或冻结策略。[R3Pilot](../evals/scale/r3.py) 负责抽样索引、头尾预览与快照引用，回查使用 ref。read 用工作区路径，search_result 或 fetch 用本次快照。快照的存在不代表可以绕过权限。
6. **记录并继续。** [Session](../agent/session.py) 追加消息及事件。后续模型请求使用重建的消息视图，原始文件内容、工具实际交付和下一轮可见内容可能不同。核算应看实际请求和 usage，不能只看磁盘文件大小。
7. **判分。** [assess](../evals/tasks.py) 对照实际新增或改动的文件、字段、工具范围及停止状态。[assess_run](../evals/scale/report.py) 再补过程检查和计费。Repo 首写前必须看到指定原文，Cache 中间阶段要正确回复收据。只有模型说完成，不能证明文件已写入。
8. **复盘。** [r4/audit.py](../r4/audit.py) 的 collect 检查清单与中断信息，contrasts 组合同题对照，describe 计算每成功成本、配对延迟与种子区间。公开表从 review 包取允许发布的列，既不需密钥也不包含对话正文。

## 第二遍 · 看清继承关系

```mermaid
flowchart TD
    A["Agent 主循环"] --> B["Experiment 虚拟工作区"]
    B --> C["Pilot 试验工具与历史"]
    C --> D["ScalePilot 结构化投影"]
    D --> E["R3Pilot 索引与快照"]
    E --> F["R4 Pilot 路由与延迟摘要"]
    A --> G["ControlAgent 交互入口"]
    G --> H["可选项目备忘"]
```

沿箭头看子类。入口实例是最下面的 R4 Pilot，运行时从子类往上找具体方法。主循环相同，消息拼装和工具执行可以由子类覆盖。特别注意 [Experiment._build_messages](../lab/runtime.py) 的策略与 [Mini 的默认实现](../agent/loop.py) 有差异。实验测到的节省不能直接写成 Mini 的默认收益。

## 第三遍 · 三分钟可复现实验

仓库根目录，Python 3.11+。以下命令不请求模型。第一条复核历史指标，第二条仅验证冻结策略能否按脚本走通。输出目录需使用新路径。

```powershell
python -m analysis.r4_baseline
python -m r4 holdout --offline --policy r4/r4-frozen.json --out eval-runs/local/demo-r4
```

在 PowerShell 查看第一条命令使用的公开数据。

```powershell
$rows = Import-Csv eval-runs/scale-r4-live-20261217/trials.csv
$rows | Where-Object { $_.stage -eq 'holdout' -and $_.seed -eq '105' -and $_.case -in '101','102' } |
    Select-Object case,arm,delivery_mode,passed,primary,requests,recovery_calls,total,cost |
    Format-Table -AutoSize
```

| 题号 | 执行臂 | 严格通过 | API 请求 | 回查 | 总 Token |
|---|---|---:|---:|---:|---:|
| 101 · 2K | full | 1 | 3 | 0 | 7,265 |
| 101 · 2K | preview | 0 | 3 | 2 | 4,455 |
| 101 · 2K | adaptive → full | 1 | 3 | 0 | 7,883 |
| 102 · 8K | full | 1 | 3 | 0 | 23,959 |
| 102 · 8K | preview | 1 | 5 | 2 | 8,349 |
| 102 · 8K | adaptive → preview | 1 | 4 | 1 | 6,174 |

**先问为什么 101 的预览最省却失败。** 它没有生成必需的文件，primary 为 missing。回查了两次也不能证明完成了交付。再问为什么 adaptive 与全文都用三次请求，输入消耗仍不同。回查工具的定义与提示可能在选择全文前就已发送。

**再看 102。** 动态策略通过多一次请求减少累计输入。与固定预览比较时，实际回查次数也不同。一次运行不能说明哪种提示更好，先回到整组的分布和对照设计。表中 delivery_mode 记录动态选择，固定策略此列为空时看 arm。

## 第四遍 · 出错时从哪查

| 现象 | 第一处检查 | 第二处检查 |
|---|---|---|
| 请求数比预期多 | 区分主模型、辅助摘要和回查 | 看主循环是否收到多个工具调用、是否提前补救 |
| Token 下降、费用上涨 | 对照 cached、output、summary_cost | 比较无折扣重算与实际价格 |
| 最终输出正确但判错 | 查看工具范围、额外改动、停止原因 | 检查首写前证据或阶段收据 |
| 恢复后有未知结果 | Session.repair_pairs 是否补了未知回执 | 核实真实终态，禁止将缺回执解释成未执行 |
| 新分析与历史合计不同 | 先看 valid、paired 和分母 | 检查排除项、零成功组、是否包含账本预占 |

完成走读后，应能独立解释一条调用链、复现一个反例、指出一个混杂变量，并说出什么新证据会改变当前推荐。
