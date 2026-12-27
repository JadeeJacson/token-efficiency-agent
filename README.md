# TEA · Token Efficiency Agent

一个可在终端操作文件的 Python 智能体，也是一套用来回答“**完成同一件事，模型能少跑多少趟**”的评测工具。每轮先验收文件、权限与副作用，再从账本核对模型请求、Token 和费用。

[**各阶段结果**](docs/results.md)　·　[离线跑通](#离线跑通)　·　[交互终端](docs/control-code.md)　·　[运行时架构](docs/runtime-architecture.md)　·　[评测集](evals/README.md)　·　[原始证据](eval-runs/README.md)

## 四个命令行智能体，使用同一模型

Selfset Dev12 包含 8 道工程题、2 道指令边界题和 2 道长消息压力题。各系统使用原生工具与 `qwen3.8-flash`，推理档位 low，每题各跑一次。2026-12-26 同批跑四方，12-27 只复测新版 TEA。

| 系统 | 整题通过 | 工程主集 | 计费请求 | 总 Token | 费用（元） | 元 / 成功题 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Pi | 12/12 | 8/8 | 197 | 5,485,248 | 1.0872 | 0.0906 |
| **TEA 新版** | **11/12** | **7/8** | **257** | **6,567,391** | **1.2895** | **0.1172** |
| DeepSeek Harness | 11/12 | 8/8 | 225 | 7,525,592 | 1.3970 | 0.1270 |
| MiniMax Code | 10/12 | 7/8 | 205 | 8,516,588 | 1.5638 | 0.1564 |
| TEA 旧版 | 10/12 | 7/8 | 304 | 8,265,571 | 1.6198 | 0.1620 |

### 新版少发了 47 次请求，省在了哪里

新版合并独立的小读取，并在授权范围内核对写后字节。整批费用下降 **20.39%**，原来因预算停止的两题均完成。S-H02 却从全过退到第 4 轮产物缺字段，提前停止也会降低消耗。

- 对齐两版共同通过的 **37 轮**，任务请求 258 → 237。仅 S-H01 的前七轮就少发 23 次请求。
- 只看两版都做完的 **9 题**，任务请求 130 → 141。原定长流程 17 轮目标未通过验证。
- 新版单独补测的 Similar4 为 **3/4**，其中一道长流程在最后一轮触及预算。

[完整复盘与边界](docs/controlcode/round2-stage-closeout.md) · [逐题变化](eval-runs/controlcode/round2-tea-only-20261227/compare.md) · [四方协议](docs/controlcode/protocol.md) · [新版开关](docs/adr/40-tea-write-receipts.md)

## 哪些改动值得做

| 研究问题 | 对照结果 | 对工程实现的影响 |
| --- | --- | --- |
| 长文件要不要一次读完 | [R4 留验](docs/r2-r4-report.md)全文和动态均 48/48，动态总费用低 42.1%，2K 小文件反而高 8.3% | 根据材料规模决定是否预览，保留按需回查 |
| 中断后要加载全部记忆吗 | [RM512](docs/research/rm512-closeout.md) 主字段已知的 48 对任务，选择性加载 48/48，全量 47/48，每成功成本低 82.25% | 先核实授权和当前状态，再取所需字段。仅适用于该组结构化设置 |
| 交付前多一步核验是否划算 | [RC1](docs/controlcode/round1-release.md) 的 14 题各重复三次，严格通过从 28/42 到 40/42，每成功费用高 14.17% | 缺陷明确时允许有限补救，计入额外成本 |

[所有阶段的样本与数字](docs/results.md) · [设计决策](docs/adr/README.md) · [实验与判分](docs/evaluation.md)

## 离线跑通

在仓库根目录使用 Python 3.11+。下面的检查使用本地脚本或公开表，无需模型密钥。重复生成矩阵时换一个新输出目录。

```bash
python -m pip install -r requirements.txt pytest
python -m evals.run --offline
python -m evals.run matrix --offline --matrix lab/first.toml --only control drop extract --group recall --out eval-runs/local/quickstart
python -m lab.results eval-runs/local/quickstart
python -m analysis.round2
```

预期文件冒烟 **3/3**。同一组 8 个输入，保留历史、丢弃历史、抽取关键信息分别通过 **8、0、8**。打开 `eval-runs/local/quickstart/trials.csv` 查失败项。最后一条命令用公开账本复算 Dev12 等四批成绩。完整回归使用 `python -m pytest -q`。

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
