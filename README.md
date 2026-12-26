# Token Efficiency Agent

在文件任务中研究 Agent 怎样减少模型请求和 Token 消耗，同时交付正确结果。先检查产物和操作范围，再计算失败、重试和辅助调用在内的整次成本。

| 想做什么 | 从这里开始 |
|---|---|
| 查看四方 Dev12 实测 | [结果、费用与长流程分析](docs/controlcode/round2-dev12.md) · [新版 TEA 策略](docs/adr/40-tea-write-receipts.md) · [单组复测](evals/control_round2/pilot/README.md#单独复测新版-tea) |
| 回看第二轮评测设计 | [下一批选题与验收计划](docs/controlcode/round2-handoff.md) · [三题实测与明细](docs/controlcode/round2-pilot.md) · [历史校准与缓存复核](docs/controlcode/round2-calibration-review.md) |
| 跑四系统首批三题 | [Linux 无 Docker 安装、预检、实测与续跑](evals/control_round2/pilot/README.md) · [ADR-39](docs/adr/39-four-agent-pilot.md) |
| 只测 TEA 长上下文缓存 | [无镜像 O、A、AB 对照](evals/cache_ab/README.md) · [ADR-38](docs/adr/38-cache-history.md) |
| 准备 ControlCode 第二轮 | [四系统离线接入与预检材料](docs/controlcode/round2-preflight.md) · [运行入口](evals/control_round2/__main__.py) · [自建评测集与运行说明](docs/controlcode/round2-selfset.md) |
| 看 ControlCode 第一轮结论 | [RC1 实测与冻结决定](docs/controlcode/round1-release.md) · [本轮 126 次明细](docs/controlcode/evidence/round1-release-live.csv) · [上一版 225 次明细](docs/controlcode/evidence/round1-verification-live.csv) |
| 复现交付核验与补读 | [V3、V6、Q6b 与三种补读策略的离线结果](docs/controlcode/round1-verification.md) · [候选实现](agent/verification.py) |
| 看 ControlCode 收尾结果 | [四批 API 实测](docs/controlcode/round1-closeout-live.md) · [621 次明细](docs/controlcode/evidence/round1-closeout/trials.csv) · [修复和留验计划](docs/controlcode/round1-closeout-plan.md) |
| 跑 ControlCode 第一轮 | [第一轮收尾专项](docs/controlcode/round1-closeout.md) · [第一轮专项三臂对照](docs/controlcode/round1-focus.md) · [第一轮修订 · 48 题与 API 命令](docs/controlcode/round1-refine.md) · [原版 24 题](docs/controlcode/round1.md) · [收尾计划](docs/controlcode/ControlCode-Release-Plan-20261222.md) · [待研究课题](docs/controlcode/ControlCode-Research-Backlog-20261222.md) |
| 看恢复与记忆实测 | [RM512 结题报告](docs/research/rm512-closeout.md) · [选型与边界](docs/adr/32-structured-memory.md) · [可复算明细](docs/research/evidence/rm512.csv) |
| 跑新一轮工程评测 | [Runtime 工程评测 v1](runtime_bench/README.md) · [研究路线](docs/research/runtime-roadmap.md) |
| 看 R5 实测 | [阶段报告与复算](docs/r5-report.md) · [R5A](eval-runs/r5a-live-20261217/) · [R5A.5](eval-runs/r5a5-live-20261218/) · [R5B](eval-runs/r5b-dev-20261218/) · [R5B.5](eval-runs/r5b5-live-20261218/) |
| 看 R2–R4 实测 | [阶段研究报告](docs/r2-r4-report.md) · [R4 公开归档](eval-runs/scale-r4-live-20261217/) · [R5–R8 路线](docs/after-r4.md) |
| 跟一次运行 | [源码与失败案例](docs/r4-walkthrough.md) · [面试演示](docs/interview.md) · [项目经历](docs/resume.md) |
| 学习 Agent | [九篇笔记](docs/roadmap.md) · [跟着一次 read 读源码](docs/mini-source-guide.md) · [逐题讲解](evals/lessons/README.md) |
| 跑评测 | [文件任务与判分](docs/evaluation.md) · [Lab 实验矩阵](docs/lab.md) · [产物归档](eval-runs/README.md) |
| 跑 R6 dev.2 中断恢复 | [Windows 分批运行、冻结与留验](r6/README.md) · [执行方案](docs/r6-plan.md) · [16 题](r6/catalog.csv) · [R6 / R7 设计](docs/r6-r7-design.md) |
| 跑 R6.1 与 R7.1 | [Windows API 命令、冻结和续跑](docs/r61-r71-run.md) · [对照与题目设计](docs/r61-r71-design.md) |
| 跑 R6.5 与 R7 | [Windows 接续与分包](docs/r65-r7-run.md) · [R6.5 恢复边界](r65/README.md) · [R7 跨会话记忆](r7/README.md) · [专项调研](docs/r6-r7-research.md) |
| 跑 R5B.5 补救与组合验证 | [批量运行与验收](r5b5/README.md) · [独立题单](r5b5/catalog.csv) · [干预策略](r5b5/hooks.py) |
| 跑 R5B 交付与 Hooks 评测 | [离线演示与分批运行](r5b/README.md) · [完整题面](r5b/catalog.csv) · [设计和判分](docs/r5b-design.md) |
| 跑 R5A 工具与上下文评测 | [分批 API 命令](r5a/README.md) · [题目和策略](r5a/catalog.csv) · [判分与假设](docs/r5a-design.md) |
| 跑 R4 分阶段评测 | [快速开始与上限](r4/README.md) · [完整题单](r4/catalog.csv) · [设计与决策规则](docs/r4-design.md) |
| 跑 R2、R3 规模实验 | [R3 题库](evals/scale/r3.csv) · [分批运行、预算与复盘](docs/pilot88-audit.md#4-r2-和-r3-运行) · [策略和假设](docs/research-plan.md) |
| 复盘 R3 实测 | [原始双包与复盘](eval-runs/scale-r3-live-20261217/) · [离线分项分析](analysis/r3_diagnostics.py) |
| 跑 88 项开发集 | [使用方法与预算](docs/pilot88.md) · [逐项查看对照](docs/pilot88-catalog.md) · [题面与规模审计](docs/pilot88-audit.md) |
| 做研究 | [研究计划与候选策略](docs/research-plan.md) · [厂商调研](docs/research-survey.md) · [共同设计规范](docs/evaluation-protocol.md) |
| 读实现 | [运行链路与接口](docs/runtime-architecture.md) · [设计决策](docs/adr/README.md) · [交互终端](docs/control-code.md) |

## 四款编程 Agent 的同模型评测

在自建 Dev12 上使用 qwen3.8-flash（low），四个 Agent 各跑 12 题，共结算 48 次试验、931 次模型请求。每题所有轮次通过才算成功，费用包含失败前的消耗。

| 历史版本 | 工程主集 | 边界题 | 长消息 | 整题通过 | 模型费用（元） |
|---|---:|---:|---:|---:|---:|
| Pi | 8/8 | 2/2 | 2/2 | 12/12 | 1.0872 |
| DeepSeek Harness | 8/8 | 2/2 | 1/2 | 11/12 | 1.3970 |
| TEA | 7/8 | 2/2 | 1/2 | 10/12 | 1.6198 |
| MiniMax Code | 7/8 | 2/2 | 1/2 | 10/12 | 1.5638 |

TEA 两次未完成均因累计 Token 预算停止。工程主集上，TEA 比 Pi 多发出 88 次请求，其中 68 次来自两道长流程题。新版候选合并独立小读取并在本地核对写后内容，已通过离线预检，实际收益待单组复测。[查看分析、数据及适用范围](docs/controlcode/round2-dev12.md)

## 离线跑通

在仓库根目录使用 Python 3.11+。下列命令无需模型密钥。重复执行时换用新输出目录。

```powershell
python -m pip install -r requirements.txt pytest
python -m pytest -q
python -m evals.run --offline
python -m evals.run matrix --offline --matrix lab/first.toml --only control drop extract --group recall --out eval-runs/local/quickstart
python -m lab.results eval-runs/local/quickstart
```

文件冒烟预期 3/3。矩阵用同一模板的 8 个输入比较三个方案，预期通过数依次为 **8、0、8**。打开 `eval-runs/local/quickstart/trials.csv` 看失败项。

以 `recall-000` 为例，脚本要拼接两份文件中的信息。丢弃第一份观察后，脚本只能答出 `UNKNOWN/X0`。多保留 37 个相关字符就能恢复 `ID30884/X0`。这验证了信息是否可见。真实模型会不会补读、补读是否更贵，需要单独测量。

[离线回归 CI](https://github.com/JadeeJacson/token-efficiency-agent/actions/workflows/ci.yml) 在 Windows 运行，Python 3.12 和 3.13 为必过项，3.11 为观察项。

## 使用交互终端

先按[配置说明](docs/evaluation.md#连接模型)准备服务。以下示例要求本机已启动支持工具调用的兼容服务。

```powershell
python main.py --config config.example.toml --profile local
```

默认 Control。`--agent mini` 启用最小工具集。加 `--read-delivery preview_ref --output-chars 256` 可体验长结果预览和本次任务内取回。交互版能执行命令和修改真实文件，请使用专用目录。连接在线服务可能计费，会话与报告可能含明文。

[版本与演示](docs/v03.md) · [面试练习](docs/interview.md) · [简历证据](docs/resume.md)

### R6.2 / R7.2（独立实验分支）

中断恢复与任务意图 / 记忆规模评测：`python -m evals.r62_r72 r62-dev`、`python -m evals.r62_r72 r72-dev`（默认仅预览，不访问 API）。见 [分阶段运行指南](docs/r62-r72-run.md)、[R6.2 设计](docs/r62-design.md)、[R7.2 设计](docs/r72-design.md)。[R6/R7 实测归档](docs/research/recovery-memory-closeout.md)和[组合留验](docs/research/rm512-closeout.md)记录了后续结果。Mini Agent 核心及历史实验保持原样。
