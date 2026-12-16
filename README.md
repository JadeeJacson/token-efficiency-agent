# Token Efficiency Agent

**减少上下文后，Agent 还能把任务做对吗？** 这个项目用 Python 实现工具调用循环，并通过可重复的对照实验追踪每次决策的代价。

[离线回归 CI](https://github.com/JadeeJacson/token-efficiency-agent/actions/workflows/ci.yml)：Windows × Python 3.11–3.13，全部步骤离线、无需密钥。

[Max 与 Flash 难题对照](docs/models.md) · [第二轮配对实验](docs/paired.md) · [运行实验](docs/lab.md) · [离线检查报告](docs/offline-check.md) · [架构决策 ADR](docs/adr/README.md) · [源码讲解与演示](docs/interview.md) · [路线图](docs/roadmap.md)

[按制作顺序学习评测题](evals/lessons/README.md) · [v0.3、CC 与归档](docs/v03.md)

**第一次读源码，先看 [第 9 篇 · 从一次 read 看懂 Mini Agent](docs/mini-source-guide.md)**。从 3 轮对话、2 次工具调用、1 个文件讲到自动判分。

[第 8 篇 · 实验设计](docs/agent-concepts/8.实验设计.md) · [技术调研与源码](docs/research-survey.md) · [四模块研究计划](docs/research-plan.md) · [策略接口与运行链路](docs/runtime-architecture.md) · [共同设计规范](docs/evaluation-protocol.md) · [Mini 核心审查](docs/mini-core-review.md)

研究从可验收的真实任务出发，联动考察工具与证据、上下文与状态、决策与执行。先核对最终产物和允许的变化，再比较整次任务的费用与耗时。调研重点包括 Claude Code、Codex 和 MiniMax Code。

## 从一次失败看项目

任务要求先读两个文件，再拼出项目编号和第二个文件的末行。下表来自同一条 `recall-000` 离线探针。三组都读完两个文件，执行也都正常结束。

| 如何处理较早的工具结果 | 最后一轮可见的工具正文字符数 | 固定脚本回答 | 终态判分 |
|---|---:|---|---|
| 保留全文 | 3,003 | `ID30884/X0` | 通过 |
| 替换成占位符 | 1,503 | `UNKNOWN/X0` | 未通过 |
| 按问题抽取相关行 | 1,540 | `ID30884/X0` | 通过 |

与占位符相比，摘录多用了 37 个字符，保住了关键编号。**这个例子验证的是信息可见性。** 字符数只包括工具正文，固定脚本不会主动补读。真实模型的成功率、Token 用量和账单仍需单独测量。

### 三步跑通（无需 API Key）

Python 3.11+，Windows PowerShell。Agent 核心使用 httpx，交互终端使用 Rich 和 prompt_toolkit，以下命令全部离线，不产生任何费用。

```powershell
git clone https://github.com/JadeeJacson/token-efficiency-agent.git
cd token-efficiency-agent
python -m pip install -r requirements.txt pytest
python -m pytest -q
```

不需要额外参数——`pytest.ini` 已带 `--basetemp=.pytest-tmp`，Windows 上缺它会让临时目录复用报一片 `PermissionError`。

```powershell
python -m evals.run matrix --offline --matrix lab/first.toml --only control drop extract --group recall --out eval-runs/local/quickstart
python -m lab.results eval-runs/local/quickstart
python -m evals.run --compare eval-runs/local/quickstart/control eval-runs/local/quickstart/drop
```

这会对同一模板的 8 个输入运行 3 种策略，预期通过数依次为 **8、0、8**，对比输出把 `drop` 每题标成 `-100%`。打开 `eval-runs/local/quickstart/trials.csv` 查看分项，再按[逐条演示](docs/interview.md)核对日志与终态。重复实验请使用新的输出目录。

接真实模型时复制 `config.example.toml` 为 `config.toml`，把密钥放进环境变量（`$env:QWEN_API_KEY = "sk-..."`，输入用 `Read-Host -AsSecureString` 不回显），再运行 `python main.py --config config.toml`。配置项与端点见[运行实验](docs/lab.md)。

## 跑过基础题后，试一次跨模块对照

合约版本选对了，退款金额仍然可能算错。下面用两对结算题分别改变记忆选版和检索范围，检查关键条款移到下一行后，哪个改动能让任务恢复。

```powershell
python -m evals.run matrix --offline --study pipeline --group settlement --seeds 2 --out eval-runs/local/settle-demo
python -m lab.results eval-runs/local/settle-demo
```

这会在同一批题上跑四种配置，共 16 次离线尝试。打开 `effects.csv` 查看分层差异，`trials.csv` 定位每个错误字段。[第二轮指南](docs/paired.md)列出 7 个实验主题、19 个模板、默认 152 对任务，以及用真实模型复跑的方法。[离线结果](docs/paired-offline.csv)保留了全部 1,216 次固定脚本尝试的分层统计。

## 第三轮 · Max 和 Flash 在同题上各能做对多少？

[模型实验手册](docs/models.md)覆盖 300 行台账上的组合优化、冲突排程和退款结算。可分别测试思考强度、Flash 辅助分类与压缩、纯规则筛选、前缀缓存和原生 Batch 文件回收。直接决策和真实工具循环分开统计。

```powershell
# 默认仅预览，无需密钥
python -m lab.models --study compare --seeds 2
python -m lab.models --study agent --only flash max max-compress --group portfolio --seeds 1
```

## 评测从哪里开始

- 日常修改后运行 `python -m pytest -q`。首次安装或改动命令入口时，额外跑一次 `python -m evals.run --offline`。根目录三个批跑脚本默认不调用模型，显式加 `-Live` 才可能计费。
- [V1 原件](evals/suites/legacy/v1/tasks.jsonl)冻结供复核。[V2.1-dev](evals/suites/v2_1_dev.py)保留为开发草稿。用 `python -m evals.run matrix --suite v2 --seeds 1` 预览题量，不发请求。9 道 bridge 单独统计。
- [共享结果交付](agent/delivery.py)处理预览与取回，[Lab 上下文策略](lab/policies.py)处理历史，[实验配置](lab/v2.toml)指定比较哪些策略。旧命令 `python -m lab.run` 仍可用。模型单轮对照、配对研究和历史探针保留在 lab，按需运行。
- [评测产物](eval-runs/README.md)分实测、离线和历史批次。以 [transform-1 的判分例子](docs/evaluation.md#过程和结果分开看)理解终态与过程的区别。

## 系统结构

```mermaid
flowchart TD
    CLI["main.py 交互终端"] --> Loop["Agent.run 主循环"]
    Eval["evals.run 文件任务或实验矩阵"] --> Engine["evals.engine.run_trial"]
    Engine --> Loop
    Engine --> Exp["lab.runtime.Experiment 实验策略"]
    Exp --> Loop
    Loop --> Model["模型客户端或离线脚本"]
    Model --> Loop
    Loop --> Tools["权限检查与工具执行"]
    Tools --> Loop
    Loop --> Events["会话与事件日志"]
    Tools --> State["文件终态与操作记录"]
    Events --> Grade["评测任务判分与汇总"]
    State --> Grade
```

图中展示多轮文件任务。BFCL 改编题只收集一次工具预测，不执行外部函数。两种环境共用[单题执行](evals/engine.py)、[判分](evals/tasks.py)和[汇总](evals/report.py)。工作区、系统提示和可用工具不同，比较策略时应固定环境。

Mini 和 Control 保持默认行为。交互入口或文件评测加 `--read-delivery preview_ref --output-chars 256` 可启用读取预览和本次任务内的 `fetch`。引用随任务结束失效。[架构说明](docs/runtime-architecture.md)列出与 Lab 的差异、回执和复核方法。

| 想做什么 | 入口 | 适用范围 |
|---|---|---|
| 交互式读写和调试 | [main.py](main.py) | 本机目录，支持流式输出、用量、确认和会话恢复 |
| 跑固定文件任务 | [evals.run](evals/run.py) | 每次在独立临时目录中执行受限读写，保留原件 |
| 做组件消融 | [evals.run matrix](evals/matrix.py) | 内存文件工具、受控故障、可组合策略、并发和续跑 |
| 核对判分规则 | [lab.meta](lab/meta.py) | 用正确样本和定向错误检查误判、漏判 |
| 收取外部客户端的单题产物 | [evals.desk](evals/desk.py) | 人工交互，只检查终态，与自建 Agent 分开统计 |

### Control Code 交互终端

默认使用 Control。传 `--agent mini` 可体验最小工具集。输入 `/cc demo` 预览[像素状态](docs/design/cc-states.svg)。实验输出默认保存在本地临时区，可用 [evals.archive](eval-runs/archive/README.md) 整理为可提交的归档。

[界面示例、观测指标和 GUI 接入](docs/control-code.md) · F1 查看快捷键，F2 勾选观测项，F3 折叠或还原右栏。输入 `/theme forest` 切换主题，`/settings save` 保存偏好。可用 `--plain` 保留滚动终端模式。

### 连接模型

按 [Windows 与 Qwen 配置说明](docs/evaluation.md)设置对应的环境变量。下例使用已配置的本地 OpenAI 兼容服务，需提前启动服务并准备支持工具调用的模型。如需自定义模型，复制示例为 `config.toml` 并将下方的 `--config` 参数改为该文件。

```powershell
python main.py --config config.example.toml --profile local
```

- `/stats` 查看用量，`/stream` 切换传输，`/v` 切换工具输出详略。
- `/thinking on|off|default` 调整兼容模型的请求选项，`/reasoning` 只改变思考片段的显示。
- `/new` 开新会话，`/save` 显示日志路径，启动时加 `--resume` 恢复最近会话，`/help` 查看全部命令。

**运行边界**　交互版可以读写真实文件并执行命令，静态确认策略不提供操作系统隔离。建议在专用工作目录运行，保留默认确认。显式指定 `--profile` 可能产生费用。密钥放在本地环境变量中，会话和报告可能含明文资料，分享前先复核。

## 如何组织实验

[六个预设](lab/options.py)用于观察整体行为。要归因到单个模块，使用矩阵中只改变一个条件的对照组。

| 想回答的问题 | 对照 | 先查什么 |
|---|---|---|
| 局部编辑能否减少整文件重写 | [control / patch](lab/first.toml) | edit 是否实际执行、最终文件是否一致 |
| 截断会丢哪一段信息 | [head / tail / control](lab/first.toml) | 目标位置、截断次数、是否补读 |
| 会话外的事实能否取回 | [session / persistent / relevant](lab/first.toml) | 是否注入了旧记录、是否选对事实 |
| 按需加载时如何找工具 | [lazy / lazy_vector](lab/second.toml) | 注册的工具、发现次数、调用轮数 |
| 提示回调并行是否值得 | [before_model / parallel_hooks](lab/second.toml) | 触发次数、合并顺序、端到端耗时 |

[实验室手册](docs/lab.md)包含开关、题组选择、公开数据导入及续跑命令。[27 篇 ADR](docs/adr/README.md)解释这些选择的适用条件及代价。

## 测试和证据

安装与全量回归见[三步跑通](#三步跑通无需-api-key)。修改入口或判分规则时，可分别运行以下检查。

```powershell
python -m evals.run --offline
python -m lab.meta
```

- [历史 V1 题集](evals/suites/legacy/v1/tasks.jsonl)有 40 道任务。[机制探针](lab/cases.py)默认从 13 个模板生成 104 个输入。
- [离线检查](docs/offline-check.md)记录了 3,952 次固定脚本尝试及[分组结果](docs/offline-by-group.csv)。其中包含对照组和预期失败，不能据此给模型排名。
- 默认元评测覆盖历史 V1 和探针。另可按[导入说明](docs/lab.md)加入 BFCL 与 GSM8K 改编题。两个公开集都改变了评测协议，成绩不与官方榜单对比。

## 继续阅读

[设计与选型](docs/adr/README.md) · [两段现场演示和面试追问](docs/interview.md) · [项目经历与证据清单](docs/resume.md) · [概念笔记](docs/agent-concepts/) · [后续阶段](docs/roadmap.md)
