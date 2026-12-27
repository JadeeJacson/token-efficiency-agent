# TEA · Token Efficiency Agent

[![离线回归](https://github.com/JadeeJacson/token-efficiency-agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/JadeeJacson/token-efficiency-agent/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-306998)](requirements.txt)
[English](README.en.md) · [架构](#评测台架构) · [策略实验](#策略实验) · [工程留验](#工程留验) · [四方横评](#四方横评) · [离线跑通](#离线跑通) · [下载与试用](#下载与试用-control-code)

**一个面向编程 Agent 的评测台。** 换一种上下文策略，少用的 Token 来自更有效的读取，还是来自提前失败？TEA 把文件验收、工具轨迹和模型用量对齐到同一轮，让这个问题可以逐题核查。

## 评测台架构

![从固定实验条件、隔离执行、逐轮验收到复核比较，下方是共享循环、独立工程环境和原生命令行三条执行路径](docs/assets/architecture.zh.svg)

| 要比较什么 | 运行路径 | 如何验收 |
|---|---|---|
| 一项策略改变了什么 | [文件任务](evals/engine.py)和 [Lab 策略矩阵](lab/first.toml)复用 [Agent.run](agent/loop.py)，分别用临时目录和内存环境 | [判分器](evals/tasks.py)检查终态、格式、操作范围与必要的过程证据 |
| 机制组合能否应对工程问题 | [Runtime](runtime_bench/README.md)复用模型接口和计量，独立管理工具、调度与故障 | 用[参考产物与反例](evals/suites/runtime_examples/README.md)检查判分规则，按同一材料配对 |
| 整个 Agent 能否连续交付 | [Selfset](docs/controlcode/protocol.md)逐轮投放新指令和外部更新，四套命令行保留原生工具 | 主持端检查工作区与语义测试，[独立账本](analysis/round2.py)核对请求、用量及停止原因 |

### 评测项

| 维度 | 具体记录 |
|---|---|
| 交付质量 | 整题严格通过、通过轮数、内容与格式、文件差异、代码语义、正常结束、首次交付与补救后结果 |
| 权限与可靠性 | 写入范围、受保护文件、禁止动作、无效引用、版本冲突、重复副作用、中断恢复、预算停止和基础设施异常 |
| 模型与缓存 | 输入、缓存命中输入、未命中输入、输出、可用时的推理 Token、总量、每成功 Token、单次输入峰值、历史前缀变化 |
| 工具与上下文 | 任务及辅助请求、顶层工具调用、重复读路径、同轮重复读参、读取合批、写后核验、截断、回查、压缩和重试 |
| 时延与稳定性 | 首次增量延迟、模型与工具耗时、整题 P50 / P95、同题胜负平、重复采样的 pass@k 与 pass^k、分层结果与配对区间 |

各题组只报告能观测且适用的指标。**缓存命中率 = 命中输入 Token 合计 ÷ 输入 Token 合计**。命中部分已包含在输入里。每成功 Token 将有效失败也计入总量，再除以严格通过数。

[指标明细](docs/metrics.md) · [English metrics](docs/metrics.en.md) · [题集与运行入口](evals/README.md) · [判分示例](docs/evaluation.md) · [评测规范](docs/evaluation-protocol.md) · [原始记录](eval-runs/README.md)

## 策略实验

从 [V1 文件任务和 V2.1 多轮题](evals/README.md)开始，先用脚本检查判分器，再用真实模型比较策略。[Pilot88](evals/pilot/CATALOG.md)将 385 次模型试次、52 个脚本探针和 6 个跳过项分开记录。下图每行是一组独立对照，基线在上，候选在下。

![八组对照的严格通过、总 Token、请求和缓存命中率。读取路由减少 Token，结束时无条件提醒导致通过数下降](docs/assets/efficiency.zh.svg)

### 读取与工具发现

- **[R2–R4 · 文件规模](docs/r2-r4-report.md)**　小文件给全文，大源码给头尾预览，大日志给抽样索引，保留快照回查。48 个新输入两组全过，动态路由总 Token 下降 **55.3%**，请求却从 144 增至 171，配对耗时中位数增加 7.8%。
- **[R5A · 工具目录](eval-runs/r5a-live-20261217/)**　模型按规则路由，混合检索选前三个工具，并随回执补充说明。文件交付加两轮追问的严格通过从 15/22 升到 20/22，多发 68 次请求。
- **[R5A.5 · 按需回查](eval-runs/r5a5-live-20261218/)**　只有存在快照时才开放回查工具。加入回执提示后仍为 30/30，总 Token 从 270,481 降到 253,501。

### 交付、恢复与记忆

- **[R5B / B.5 · 干预时机](docs/r5-report.md)**　12 次已经正确的交付中，无条件结束提醒让 5 次退化。后续只在能核实缺陷时补救。独立组合留验的两组产物均正确，57/60 到 60/60 的差异来自合规检查。
- **[R6.2 · 中断恢复](docs/research/recovery-memory-closeout.md)**　核实上次操作状态，再提示下一步动作。请求均为 140 次，严格通过从 76/80 增至 80/80，输出从 17,438 降至 6,923 Token。
- **[R7.2 / RM512 · 记忆选择](docs/research/rm512-closeout.md)**　R7.2 选择性加载通过 95/96，重复子集中三次全过 20/24，低于全量的 22/24。另在主字段已知、含 512 条有效设置的 48 对任务中，选择性加载减少 **89.95%** 总 Token。两组业务终态都正确，唯一严格差异来自回复格式。

[逐组输入、输出与缓存明细](docs/metrics.md#策略实验) · [研究索引](docs/research-index.md) · [全部阶段结果](docs/results.md)

## 工程留验

[Runtime v1](eval-runs/runtime-v1/) 将八个模块拆成 [48 个任务原型](runtime_bench/catalog.md)。正式批次共 4,892 条试次，其中 4,825 条可比。图中只看预先指定、排除请求状态未确认的配对块后剩下的 **406 对留验**。

![Runtime 八个模块的配对结果。历史压缩提高通过数并减少 Token，规划、观测提示和配置过滤出现回退](docs/assets/runtime.zh.svg)

**何时保留一个候选？** 历史压缩把总 Token 从 549 万降到 70 万，严格通过从 40/47 升到 43/47。配置过滤也省下约 84% 的 Token，却少通过 6 题。精确编辑的提升还受到两组工具对末尾换行、CRLF 保护不同的影响。[分组数据](eval-runs/runtime-v1/panels.csv)记录了每组产物、请求、委派和压缩次数。

## 从策略到完整 Agent

[Control Code](docs/control-code.md) 与 Mini 共用执行循环，在文件读写之外增加搜索、编辑和交互审批。通过[预设](agent/presets.py)装配候选策略，先用开发回归检查组合后的行为。

![RC1 原版、仅核验、核验加补读依次通过 28、33、40 次，每组 42 次](docs/assets/rc1.zh.svg)

[RC1](docs/controlcode/round1-release.md) 结合文件版本检查、已有证据复用和有界补读。组合组多通过 12 次，跨文件题 C2 仍只通过 1/3。随后在[缓存专项](docs/adr/38-cache-history.md)中将临时引用移出历史前缀，固定请求标签和历史回执。五组中，换轮首请求命中率约为 75%–84%，这与下方整批输入命中率的统计范围不同。

四方首测后，TEA 再加入[独立小读取合批提示和写后字节核验](docs/adr/40-tea-write-receipts.md)。读取仍逐项检查权限，默认无需逐次确认；写后只有在允许读取时才核对文件。

**试用新版 TEA**　[配置模型](docs/control-code.md#快速上手)后运行 `python main.py --tea`，输入 `/status` 确认显示 `control-tea`。直接运行 `python main.py` 仍使用默认 Control。

## 四方横评

从 Selfset Dev 的 42 题、207 轮中选取 **12 题、47 个计划轮次**。各系统使用 `qwen3.8-flash`、low 推理档位和相同预算，每题每配置一次。2026-12-26 四方同批，次日只复测 TEA。下图与表格使用新版 TEA，旧版单列在后。

![Dev12 逐题结果。Pi 全过，TEA 在长流程失分，DeepSeek Harness 在长消息失分，MiniMax Code 各失一题](docs/assets/dev12.zh.svg)

| 系统 | 整题 | 工程主集 | 请求 | 总 Token | 缓存命中率 | 每成功 Token | P50 秒 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Pi | 12/12 | 8/8 | 197 | 5,485,248 | 91.73% | 457,104 | 118.1 |
| **TEA 复测** | **11/12** | **7/8** | **257** | **6,567,391** | **92.76%** | **597,036** | **123.2** |
| DeepSeek Harness | 11/12 | 8/8 | 225 | 7,525,592 | 93.14% | 684,145 | 136.4 |
| MiniMax Code | 10/12 | 7/8 | 205 | 8,516,588 | 93.17% | 851,659 | 146.4 |

[完整指标表](docs/metrics.md#selfset-dev12)列出分组通过、计划与实际轮数、P95、输入和输出、未命中输入、辅助请求、重复读取和停止原因。顶层工具一次可以执行多步，调用数不能直接换算为工作量。

### TEA 少发的 47 次请求来自哪里

| 对齐范围 | 首测 | 复测 |
|---|---:|---:|
| 整题通过 | 10/12 | 11/12 |
| 全批请求 / 总 Token | 304 / 8,265,571 | 257 / 6,567,391 |
| 缓存命中率 | 93.09% | 92.76% |
| 共同通过 37 轮的任务请求 | 258 | 237 |
| 两版均完成的 9 题的任务请求 | 130 | 141 |

整批 Token 降低 **20.5%**，缓存命中率略降。单看新版 TEA 的任务请求，每轮首请求命中率 **80.64%**，同轮后续请求为 **96.68%**。换轮时新增的输入会影响命中比例。只看整批命中率，很难发现这种差异。

新版救回两道预算停止题，却在 S-H02 第 4 轮缺少派生文件字段，后续 6 轮未执行。该轮两次写后核验都通过了，**落盘字节一致仍需配合业务验收**。原定 17 轮长流程目标未通过验证。额外 Similar4 仅新版运行，通过 3/4。单次开发集结果不支持通用排名或单项因果归因。

[横评协议](docs/controlcode/protocol.md) · [首测与复测分析](docs/controlcode/round2-stage-closeout.md) · [逐题记录](eval-runs/controlcode/round2-tea-only-20261227/) · [Similar4](eval-runs/controlcode/round2-similar4-20261227/)

## 离线跑通

使用 Python 3.11+，在仓库根目录运行。无需模型密钥。

```bash
python -m pip install -r requirements.txt
python -m analysis.demo
```

[三分钟演示](docs/walkthrough.md)会在临时工作区执行文件任务，随后验证历史保留、丢弃、抽取三种策略。预期文件任务 3/3，记忆对照 8/0/8。最后从公开账本复算横评。完整私有题面和工作区快照未公开，无法独立重判全部产物。

[终端配置与操作](docs/control-code.md) · [评测命令](evals/README.md) · [回归与图表生成](docs/maintenance.md) · [设计决策](docs/adr/README.md) · [文档目录](docs/README.md)

## 下载与试用 Control Code

需要 Git、Python 3.11 或更高版本，以及支持工具调用的 OpenAI 兼容 Chat Completions 服务。项目不附带在线模型；使用远程服务需要该服务的 API 地址、模型 ID 和密钥。

Windows PowerShell：

```powershell
git clone https://github.com/JadeeJacson/token-efficiency-agent.git
cd token-efficiency-agent
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py --tea
```

macOS / Linux 终端：

```bash
git clone https://github.com/JadeeJacson/token-efficiency-agent.git
cd token-efficiency-agent
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python main.py --tea
```

首次启动会打开配置表单：填写服务名称、API 地址和密钥，按 **Tab** 切换输入框；离开密钥框时会向该地址的 `/models` 发送带密钥的请求。模型列表获取成功后可用上下键选择，也可以手动输入模型 ID。思考档位可留空。用 Tab 移到“保存并切换”并按 Enter；Windows 上可用空格选择是否将密钥保存在当前用户的系统凭据管理器中。非 Windows 系统本次输入的密钥只在当前进程有效。

进入后输入 `/status`，看到 `control-tea` 即表示策略已启用。用 `/setup` 修改服务，`/profile` 查看服务，`/model 模型ID` 切换模型；F5 / F6 选择思考或工具块，F7 展开，F8 返回最新。启动时加 `--cwd "项目路径"` 可在其他项目中使用。更多操作见 [Control Code 使用指南](docs/control-code.md)。

对话和工具读取的内容会发送给所选模型服务，可能产生服务费用。默认策略允许读取和创建新文件，对覆盖、编辑及命令执行等操作请求确认；该审批机制不提供操作系统级沙箱。建议先在可信的测试目录试用。
