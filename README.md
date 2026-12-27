# TEA · Token Efficiency Agent

[![Offline CI](https://github.com/JadeeJacson/token-efficiency-agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/JadeeJacson/token-efficiency-agent/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-306998)](requirements.txt)
[English](README.en.md) · [三分钟演示](docs/walkthrough.md) · [研究索引](docs/research-index.md)

**完成同一件事，Agent 能少调用几次模型？** TEA 用 Python 实现了终端代码助手 Control Code 和一套独立评测工具。助手能查找、编辑文件并执行命令。评测逐轮验收文件内容与操作范围，再核对整次任务的请求、Token 和费用。

[**各阶段结果**](docs/results.md)　·　[离线跑通](#离线跑通)　·　[交互终端](docs/control-code.md)　·　[运行时架构](docs/runtime-architecture.md)　·　[评测集](evals/README.md)　·　[原始证据](eval-runs/README.md)

## 四个命令行智能体，使用同一模型

Selfset Dev12 包含 8 道工程题、2 道指令边界题和 2 道长消息压力题。各系统使用原生工具与 `qwen3.8-flash`，推理档位 low，每题各跑一次。2026-12-26 同批跑四方，12-27 只复测新版 TEA。

![Dev12 四方横评和 TEA 单组复测，按整题成功数、估算费用和请求数对照](docs/assets/dev12.zh.svg)

新版 TEA 通过 **11/12**，与 DeepSeek Harness 相同。只看工程主集，两者分别通过 **7/8** 和 **8/8**。Pi 通过 12/12，费用最低。每题一次的自建开发集只描述这批任务。[完整表格与版本](docs/controlcode/round2-stage-closeout.md)列出各组分母、Token 和每成功费用。

### 新版少发了 47 次请求，省在了哪里

新版提示模型合并独立的小读取，并在授权范围内核对写后字节。整批费用下降 **20.39%**，原来因预算停止的两题均完成。S-H02 却从全过退到第 4 轮产物缺字段，提前停止也会降低消耗。

- 对齐两版共同通过的 **37 轮**，任务请求 258 → 237，费用低 17.9%。仅 S-H01 的前七轮就少发 23 次请求。
- 只看两版都做完的 **9 题**，任务请求 130 → 141。原定长流程 17 轮目标未通过验证。
- 新版单独补测的 Similar4 为 **3/4**，其中一道长流程在最后一轮触及预算。

[完整复盘与边界](docs/controlcode/round2-stage-closeout.md) · [逐题变化](eval-runs/controlcode/round2-tea-only-20261227/compare.md) · [四方协议](docs/controlcode/protocol.md) · [新版开关](docs/adr/40-tea-write-receipts.md)

## 运行时设计

![Mini、Control Code 与评测的运行边界](docs/assets/architecture.zh.svg)

从 [Agent.run](agent/loop.py) 跟到[工具审批](agent/policy.py)、[写入前的版本检查和写后核验](agent/guarded_files.py)，再看[运行账本复算](analysis/round2.py)。[预设装配](agent/presets.py)把实验开关与默认行为分开。上述新版组合需要显式启用。

## 哪些改动值得做

| 研究问题 | 对照结果 | 对工程实现的影响 |
| --- | --- | --- |
| 长文件要不要一次读完 | [R4 留验](docs/r2-r4-report.md)全文和动态均 48/48，动态总费用低 42.1%，2K 小文件反而高 8.3% | 根据材料规模决定是否预览，保留按需回查 |
| 中断后要加载全部记忆吗 | [RM512](docs/research/rm512-closeout.md) 主字段已知的 48 对任务，选择性加载 48/48，全量 47/48，每成功成本低 82.25% | 先核实授权和当前状态，再取所需字段。仅适用于该组结构化设置 |
| 交付前多一步核验是否划算 | [RC1](docs/controlcode/round1-release.md) 的 14 题各重复三次，严格通过从 28/42 到 40/42，每成功费用高 14.17% | 缺陷明确时允许有限补救，计入额外成本 |

[所有阶段的样本与数字](docs/results.md) · [设计决策](docs/adr/README.md) · [实验与判分](docs/evaluation.md)

## 离线跑通

Python 3.11+，在仓库根目录运行。无需密钥，重复运行会新建报告目录。

```bash
python -m pip install -r requirements.txt
python -m analysis.demo
```

演示会执行三道文件任务，比较三种历史保留策略，再从归档复算新旧版成绩。[演示讲解](docs/walkthrough.md)包含失败轨迹和源码入口。

<details>
<summary>分步执行与运行测试</summary>


在仓库根目录使用 Python 3.11+。下面的检查使用本地脚本或公开表，无需模型密钥。重复生成矩阵时换一个新输出目录。

```bash
python -m pip install -r requirements.txt pytest
python -m evals.run --offline
python -m evals.run matrix --offline --matrix lab/first.toml --only control drop extract --group recall --out eval-runs/local/quickstart
python -m lab.results eval-runs/local/quickstart
python -m analysis.round2
```

预期文件冒烟 **3/3**。同一组 8 个输入，保留历史、丢弃历史、抽取关键信息分别通过 **8、0、8**。打开 `eval-runs/local/quickstart/trials.csv` 查失败项。最后一条命令用公开账本复算 Dev12 等四批成绩。完整回归使用 `python -m pytest -q`。

</details>

## 使用交互终端

![Control Code 本地模拟会话](docs/assets/control-code.svg)

按[配置说明](docs/evaluation.md#连接模型)启动支持工具调用的本地兼容服务，再运行下面的命令。图为本地模拟对话与示例用量。

```bash
python main.py --config config.example.toml --profile local
```

默认使用 Control，`--agent mini` 切换到基础工具集。交互程序可以执行命令、修改真实文件，请使用专用目录。在线服务可能产生费用，会话与报告可能包含明文。新版复测组合需要[单独启用](evals/control_round2/pilot/README.md#单独复测新版-tea)。

## 仓库导航

| 目录 | 内容 |
| --- | --- |
| [agent](agent/) · [control](control/) · [ui](ui/) | 模型协议、工具循环、审批、文件版本与终端 |
| [evals](evals/README.md) · [lab](lab/) | 版本化题库、隔离工作区、实验矩阵与判分 |
| [r6](r6/) · [r7](r7/) · [recovery_memory](recovery_memory/) · [runtime_bench](runtime_bench/) | 恢复、记忆与运行时实验 |
| [eval-runs](eval-runs/README.md) · [analysis](analysis/) | 公开证据、校验工具与统计复算 |
| [tests](tests/) · [scripts](scripts/README.md) · [docs](docs/README.md) | 回归、Windows 命令和完整文档 |
