# 用两次现场演示讲清 Agent 评测

[项目首页](../README.md) · [决策索引](adr/README.md) · [简历证据](resume.md)

如果还没理清模型、工具、会话和评分器的关系，先用[源码学习笔记](mini-source-guide.md)跟完一次三轮任务。

## 30 秒介绍

> 我研究的是 Agent 怎样减少上下文开销，同时把任务做对。我用文件终态、工具范围和停止状态分别验收，在 48 个新的合成输入上比较全文、固定精简和动态路由。动态和全文都是 48 次通过，动态每成功成本低了 42.1%。拆开看，8K 全部节省，2K 却有 23 次更贵。所以我保留了大文件候选，并把工具定义的开销列为下一次要验证的变量。

## 五轮模拟追问

| 面试官 | 建议答题要点 |
|---|---|
| 你个人做了哪些决定？ | 结合真实分工讲质量优先、亲自运行 API、提出预算与波动问题，以及如何复核失败。区分实验决策、AI 辅助编码和亲手改动 |
| 1,448 次就有 1,448 个独立样本吗？ | 同一材料会跨策略与轮次复用。留验有 48 个输入、144 次运行，按 12 个种子整体重抽样 |
| 为什么不用总 Token 直接排序？ | 3 次复用下，固定摘要减少 37.1% Token，费用却增加 51.4%。说明缓存输入和输出定价，再解释失败摊销 |
| 42.1% 是动态选择本身带来的收益吗？ | 这是相对全文的整体差值。相对固定精简只低 2.9%，区间跨零。两种提示也未完全对齐，下一步要做等提示对照 |
| 怎样设计一次能推翻结论的实验？ | 换独立材料、对齐提示与工具、调整文件分布。如果主要是小文件或延迟优先，动态路由可能落后。给出回退条件 |

打开[案例走读](r4-walkthrough.md)，先展示 case 101 和 102，再让对方任选一个种子。下面两项离线演示用于说明机制，真实效果以[阶段报告](r2-r4-report.md)为准。

开场只讲一个问题。若被问到个人分工，先讲自己实际做过的设计、运行和核对，再说明 AI 辅助实现了哪些部分。尚未亲手复现的环节可以直接指向仓库记录。

## 演示一　正常结束，答案为什么仍然错？

**适合评测、数据和可靠性方向，约 3 分钟。** 环境是 Python 3.11+ 和 httpx，无需 Key。以下命令在仓库根目录执行，输出到新目录。

### 1. 先给出可被推翻的预测

打开 [recall 题目生成器](../lab/cases.py) 和 [对照矩阵](../lab/first.toml)。任务需要从第一份文件取得项目值，从第二份文件取得末行。预测是，若删除唯一包含项目值的旧结果，且脚本不补读，就会丢失前半段答案。若抽取时保住对应行，脚本应能完成任务。

三组的工具单次返回上限相同。矩阵都设置了 1,800 个工具正文字符的软预算，control 不启用压缩，drop 和 extract 启用不同策略。

```powershell
python -m lab.run --offline --matrix lab/first.toml --only control drop extract --group recall --out eval-runs/interview
python -m lab.results eval-runs/interview
```

先看控制台中的 `compressed`。预期三组分别为 0、8、8。若三个值都为 0，要先确认输入是否超过阈值。没有触发就不能用分数相同来判断策略无效。

### 2. 对齐同一个试次

```powershell
python -m evals.review eval-runs/interview/drop --id recall-000 --trial 1
python -m evals.run --compare eval-runs/interview/control eval-runs/interview/drop
```

三组都依次读了 a.txt、b.txt。读完第一个文件时，工具正文共有 1,507 个字符。第二次读取又带来 1,496 个字符，于是下一次请求构造时需要处理 3,003 个字符。

| recall-000 最后一次请求 | control | drop | extract |
|---|---:|---:|---:|
| 本轮被压缩的旧结果条数 | 0 | 1 | 1 |
| 工具正文字符数 | 3,003 | 1,503 | 1,540 |
| 返回文本 | ID30884/X0 | UNKNOWN/X0 | ID30884/X0 |
| 两个读取检查 | 通过 | 通过 | 通过 |
| 停止原因 | final | final | final |
| 答案检查 | 通过 | 未通过 | 通过 |

从报告反查时，可以在仓库根目录运行 `python`，将下面的代码粘贴到解释器，最后输入一个空行。它只读本地数据，先用题号找对应的运行，再取最后一条 context 事件。文件名包含随机 ID，不宜按文件名排序配对。

```python
import json
from pathlib import Path

for arm in ("control", "drop", "extract"):
    folder = Path("eval-runs/interview") / arm
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    row = next(t for t in report["trials"] if t["id"] == "recall-000" and t["trial"] == 1)
    lines = (folder / row["trace"]).read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines]
    last = next(e for e in reversed(events) if e.get("event") == "context")
    outcome = json.loads((folder / row["outcome"]).read_text(encoding="utf-8"))
    print(arm, last["tool_chars"], last["compressed"], outcome["answer"], row["passed"])
```

输入 `exit()` 返回终端。

### 3. 面试官继续追问时

**“我在日志里明明还能看到编号，为什么说它被删了？”**

日志保存当时的工具结果。[compact](../lab/runtime.py) 只改发给下一轮的消息副本，原始会话仍然有那一行。可以在 `Experiment._build_messages` 中给调用 compact 之后的一行打断点，同时查看 `self.session.messages` 和 `msgs`。事件的 tool_chars 记录了长度，不能单独证明具体保留了哪句话。

**“为什么两次 read 都成功了还要判失败？”**

[assess](../lab/cases.py) 分开检查执行是否结束、是否实际请求了指定读取以及答案是否正确。读过不代表最终用对。再举一个反例，模型可能说“写好了”，但环境里没有目标文件。[测试用例](../tests/test_03_eval.py) 对此单独断言。

**“既然 extract 通过 8/8，可以上线吗？”**

八个输入出自同一模板。固定脚本只查可见文本，不能主动补读，抽取器又能利用问题中的项目名。应补充无字面重合、同名干扰和需要合并多行的任务，再测真实模型。比较成功率、补读次数、总 Token 和每次成功摊销。若成功率上升来自额外重试，也要报告延迟。

**“你已经证明省下多少 Token 了吗？”**

没有。这里计量的是工具正文字符，没计入系统提示、工具定义和生成内容。真实用量来自模型的 usage。如果某次缺失，项目将相关累计值标为未知。没有模型计费数据，不能写成本降幅。

## 演示二　重复检测为什么同时漏报和误报？

**适合应用开发和工程方向，约 2 分钟。** 对照 [原始实现](https://github.com/JadeeJacson/token-efficiency-agent/blob/4b1e661a7bead139c782980f31b54ff1e8acc05c/agent/loop.py) 和 [修复后的循环](../agent/loop.py)。

| 步骤 | 观察 | 解释 |
|---|---|---|
| 第一轮读取 a.txt，ID 为 1 | 记录这次调用 | ID 用来配对工具结果 |
| 第二轮相同参数，ID 为 2 | 旧实现漏报 | 比较完整结构时，不同 ID 掩盖了相同操作 |
| 上轮结束后发起新任务 | 旧实现可能误报 | 从历史倒查又取到相同旧记录，缓存状态跨任务保留 |
| 修复后再运行 | 只在第三次模型请求前提醒 | 比较本次任务相邻两轮的工具名与有序参数，任务入口重置状态 |

```powershell
python -m pip install pytest
python -m pytest -q tests/test_03_eval.py -k repeated
```

打开 [回归测试](../tests/test_03_eval.py) 中的 `test_repeated_across_ids_but_not_tasks`。测试注入四个回复，直接检查每次请求的最后一条消息角色。同时跑提醒开启和关闭两种情况。关闭提醒时仍要在工具事件中观察到重复。

**“为什么不在第二次调用前直接阻止？”** 有些读取是为了确认状态已变化。当前机制在生成下一次请求时提醒，第二次调用已经执行。对于不能重复提交的写操作，应另做操作标识与幂等校验。相邻相等也无法发现 A、B 交替的循环。

## 五个容易被继续追问的细节

| 追问 | 回答落点 | 证据 |
|---|---|---|
| 流式回答中断时会不会执行半条工具调用？ | 按 index 收集分片，缺失结束标记或发生截断时不进入执行。已经完成的前几轮不会自动回滚 | [ADR-02](adr/02-stream.md) |
| 三次尝试两次成功，pass@2 和 pass^2 各是多少？ | 无放回一共三种组合，至少一次成功为 1，全部成功为 1/3。若假设每次独立且已知成功概率 2/3，则另一种计算是 8/9 和 4/9。要先说清使用的估计方式 | [ADR-22](adr/22-metrics.md) |
| 为什么不用大模型当所有题的裁判？ | 文件终态可以直接验证。开放式任务才需要引入裁判，并对照独立人工标注测偏差 | [ADR-19](adr/19-grading.md) |
| 3,952 次实验是否足以声称统计显著？ | 同一批模板在不同组反复运行。先按独立任务或模板定义分析单位，同题配对，报告差异与不确定性。当前只做描述性对比 | [ADR-21](adr/21-offline.md) |
| 哪些部分最想重构？ | 基础循环与 Experiment 共用生命周期，但各自实现工具执行和策略检查。先给授权与执行结果建立共同契约，用跨入口测试锁定行为，再考虑合并 | [ADR-08](adr/08-isolation.md) |

## 面试前的独立练习

1. 不看讲稿，手画一次用户任务、两次模型请求、一次工具调用和最终评分的先后顺序。
2. 把三组实验都加上 `--set budget=4000`，换一个新输出目录。先预测触发次数，再验证。这个反例可以检查自己是否懂得控制变量。
3. 独立写一条新任务和两个错误样本，明确什么证据会让你修改判分标准。能把自己做的改动指到具体提交，比背完整份架构图更有说服力。
