# Token Efficiency Agent

**从 Agent 运行时的效率研究，到可观测、可核验的代码助手 ControlCode。**

[![Offline CI](https://github.com/JadeeJacson/token-efficiency-agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/JadeeJacson/token-efficiency-agent/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-306998)](requirements.txt)
[![Architecture decisions](https://img.shields.io/badge/ADR-32-64748b)](docs/adr/README.md)

[English](README.en.md) · [设计](#设计) · [实测](#实测与选型) · [快速开始](#离线跑通) · [研究索引](docs/research-index.md)

TEA 研究一个具体问题：**Agent 如何在正确完成任务的前提下，减少不必要的上下文、模型请求与执行开销？**

项目用 Python 实现可插拔的 Agent 循环，通过真实文件和受控实验环境比较工具、上下文、记忆与恢复策略，再将有证据支持的方案逐步集成到 ControlCode。评测以实际文件、操作范围和交付状态为依据，同时计量整次任务的模型消耗。

| R4 · 文件结果路由 | RM512 · 选择性记忆 | ControlCode RC1 · 开发分支 |
|---|---|---|
| **−42.1%** 每成功模型费用 · 48/48 → 48/48 | **−82.25%** 每成功模型费用 · 47/48 → 48/48 | **66.7% → 95.2%** 严格通过 · 28/42 → 40/42 |

![ControlCode 琥珀主题终端](docs/control-code.svg)

<sub>ControlCode 终端示例：本地脚本模型与示例用量。可切换主题、折叠观测区、查看缓存、费用、上下文及工具轨迹。</sub>

## 设计

- **共享一个运行内核。** Mini 使用最小工具集，Control 增加编辑、搜索与交互能力；不同策略通过配置或适配器接入，不为每个实验复制主循环。
- **以交付作为约束。** 文件写对、收到必要证据、没有超出操作范围、按要求结束，是各实验判断成功的依据；只发出更少的请求并不构成成功。
- **保留可核验的成本。** 将缓存命中、辅助模型、补读和失败试次纳入计量。用同题配对、冻结留出与分项反例决定策略，区分研究候选和产品默认。

![TEA 项目架构：交互入口和评测环境共享 Agent 循环，独立评测核验终态与计量](docs/assets/architecture.zh.svg)

| 模块 | 实现 |
|---|---|
| 模型与执行循环 | [httpx 模型协议适配器](agent/model.py) · [Agent.run](agent/loop.py) · [工具权限](agent/policy.py) · [会话日志](agent/session.py) |
| 工具与上下文 | [工具及读取引用](agent/tools.py) · [结果交付与快照](agent/delivery.py) · [编辑、搜索及项目记忆](agent/capabilities.py) |
| ControlCode | [交互装配](main.py) · [控制器与观测](control/) · [终端渲染](ui/) · [计量](agent/metrics.py) |
| 实验与判分 | [真实文件评测](evals/engine.py) · [任务验收](evals/tasks.py) · [可切换策略矩阵](lab/options.py) · [内存实验适配器](lab/runtime.py) · [独立工程评测](runtime_bench/) |
| 复现与审计 | [版本指纹](evals/provenance.py) · [元评测](lab/meta.py) · [报告与复核](evals/review.py) · [归档](eval-runs/README.md) |

[运行链路](docs/runtime-architecture.md) · [ControlCode 使用指南](docs/control-code.md) · [架构决策 ADR](docs/adr/README.md)

## 实测与选型

以下为已经完成并归档的真实模型对照，费用按各次实验的模型用量与价表复算，包含计分失败试次。各研究使用不同任务和策略，不合并成一个总分。

### 01 · 工具结果与上下文：按需要提供原文

超长文件不必每次完整发给模型。R4 冻结文件路由，小结果直接交付，大源码采用头尾预览、大日志采用抽样索引，并保留回查原文的能力。

![R4 和 RM512 的相对每成功模型费用及严格通过数](docs/assets/efficiency.zh.svg)

R4 的 48 个独立合成留出输入中，全文与动态路由均通过 **48/48**；总 Token 从 690,306 降至 308,558，每成功模型费用降低 **42.1%**。混合样本的配对耗时中位数增加 7.8%，且 2K 档 23/24 反而更贵。保留按文件形态和规模选择的候选，而非全局打开精简。

[研究结论及反例](docs/r2-r4-report.md) · [逐次数据](eval-runs/scale-r4-live-20261217/trials.csv)

### 02 · 恢复与记忆：只加载相关的有效记录

恢复时重新核实可能发生的动作和当前状态，记忆只提供必要的记录与关联字段，不替代权威工具回查。

RM512 固定恢复策略和接口，在 512 条有效设置、主字段已知的 48 个配对留出任务中，全量加载严格通过 **47/48**，选择性加载 **48/48**；总 Token 减少 89.95%，每成功模型费用降低 **82.25%**。两个方案的主留验业务终态均完全正确；唯一严格差异来自回复格式。该结果不证明通用检索能力或最优规模阈值。

[结题报告](docs/research/rm512-closeout.md) · [逐次数据](docs/research/evidence/rm512.csv) · [选型记录](docs/adr/32-structured-memory.md)

### 03 · 从策略实验到 ControlCode

在共享内核之上，第一轮候选组合版本检查、明确的交付目标、已有证据复用和有界补读。在 [RC1 开发分支结项](https://github.com/JadeeJacson/token-efficiency-agent/blob/fbcbb952b636f545d1ac07ff907038546307596b/docs/controlcode/round1-release.md) 的 14 道开发回归题、每组 3 次独立采样中，真实模型取得如下成绩：

![ControlCode RC1 三组严格交付率与每成功模型费用](docs/assets/rc1.zh.svg)

原版、仅核验、核验结合直接补读的严格通过分别为 **28/42、33/42、40/42**。组合相对仅核验的每成功费用降低 7.09%，但相对原版高 14.17%；跨文件题 C2 仍为 1/3。RC1 冻结为下一轮候选，未更改 main 的默认策略。这不是独立外部榜单成绩；第二轮系统横评结果待运行、复核后单列。

[RC1 实测报告](https://github.com/JadeeJacson/token-efficiency-agent/blob/fbcbb952b636f545d1ac07ff907038546307596b/docs/controlcode/round1-release.md) · [126 次明细](https://github.com/JadeeJacson/token-efficiency-agent/blob/fbcbb952b636f545d1ac07ff907038546307596b/docs/controlcode/evidence/round1-release-live.csv)

### 评测基础设施

每个试次固定初始材料和允许操作，隔离工作区或虚拟环境，分别记录终态、格式、合规、适用过程、请求、Token、缓存与耗时。记录题集、评分器、策略和运行时指纹，为重放、重判、消融和失败归因保留证据。固定脚本检查机制与判分器，真实模型试次检验效果，两者分别报告。

[评测规范](docs/evaluation-protocol.md) · [Pilot88 目录](docs/pilot88-catalog.md) · [Runtime 工程评测](runtime_bench/README.md) · [全部研究与数据索引](docs/research-index.md)

## 离线跑通

Python 3.11+，无需密钥。从仓库根目录执行：

```powershell
python -m pip install -r requirements.txt pytest
python -m pytest -q
python -m evals.run --offline
python -m lab.run --offline --matrix lab/first.toml --only control drop extract --group recall --out eval-runs/local/quickstart
python -m lab.results eval-runs/local/quickstart
```

文件冒烟预期 3/3。recall 对照 8 个输入预期为 **8、0、8**，用于验证信息可见性，而非模型胜率。重复运行使用新输出目录。[Windows CI](https://github.com/JadeeJacson/token-efficiency-agent/actions/workflows/ci.yml) 的 Python 3.12、3.13 为必过项，3.11 为观察项。

在不调用模型的前提下复算首页前两组历史数据：

```powershell
python -m analysis.r4_baseline
python -m analysis.rm512_closeout
```

## 使用 ControlCode

先按[配置说明](docs/evaluation.md#连接模型)设置服务；把真实密钥放在本机环境变量里。下例要求本机已启动兼容的工具调用服务。

```powershell
python main.py --config config.example.toml --profile local
```

默认 Control，`--agent mini` 使用最小内核，`--plain` 使用普通终端。F1 查看快捷键，F2 选择观测项，F3 折叠面板；`/ui eval` 展示任务轨迹。项目记忆默认关闭，显式启用。

交互版可执行 Shell 并修改真实文件，请在专用工作目录运行、保留默认确认；会话及导出可能包含原文。在线服务可能计费。[配置与使用手册](docs/control-code.md) · [工具结果与回查](docs/runtime-architecture.md)

## 研究与版本

[研究地图](docs/research-plan.md) · [完整实验索引](docs/research-index.md) · [架构决策](docs/adr/README.md) · [归档与复算](eval-runs/README.md)

Mini 和 Control 的运行行为、实验策略和题集版本分别管理。保留原始分数、失败案例与对应源码版本；候选结果不等于产品默认策略。后续独立系统对照将按冻结协议发布，不与历史机制实验混算。
