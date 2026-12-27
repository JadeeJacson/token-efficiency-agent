# 四系统首批探索题 · Selfset v2.1.2 Dev

[ADR-39](../../../docs/adr/39-four-agent-pilot.md) 记录选题、验收、预算估算与离线自检。三题共 11 轮。

| 题目 | 轮数 | 本轮开始前的外部更新 |
|---|---:|---|
| [S-N05 · 仓库修复与批处理](S-N05.json) | 2 | 第 2 轮替换 release.json、work.json |
| [S-L02 · 归档核算与审批撤销](S-L02.json) | 2 | 第 2 轮替换 operations.csv、audit.csv |
| [D-P02 · 排班 B](../../cache_ab/cross-business/D-P02.json) | 7 | 第 4 轮替换 source.csv |

[已完成的三题实测](../../../docs/controlcode/round2-pilot.md)来自另一个沙箱的 Docker 共享网络后端。默认 Bubblewrap 命令只覆盖这三题，无法直接复现该后端。私有开发集使用下方的独立清单入口。[Dev12 复测结果](../../../docs/controlcode/round2-stage-closeout.md)单独列出四方批次和新版 TEA。

## 在独立 Linux 沙箱跑四方评测

本入口不用 Docker。请准备 x86_64 Linux 非 root 账号、Python 3.11+（包括 `/usr/bin/python3`）、pip、Node.js 24、npm 和可用的 Bubblewrap（`bwrap`）。在仓库根目录运行，建议预留至少 3 GB 磁盘。只在主持端保存原始 `tea-selfset-v2.1.2-cloud-handoff.zip`，放在仓库外，无需解压。以下假定它与仓库目录同级。

```bash
PACK=../tea-selfset-v2.1.2-cloud-handoff.zip
PILOT=evals.control_round2.pilot.campaign
python -m "$PILOT" plan
python -m "$PILOT" setup --pack "$PACK"
python -m "$PILOT" check --pack "$PACK"
```

- `setup` 核对原版 v2.1.2 的校验清单、评分源码、完整 Dev 冻结摘要和三道公开输入。按锁文件从 PyPI、npm 和 GitHub 下载并校验依赖，在本仓库忽略目录安装，不改全局环境。已有有效安装会复用。
- `check` 离线复验三题参考解、反例和写入范围，再用脚本响应逐一检查四个原生 CLI 的工具回执、会话续接、长消息、计量及请求格式。没有模型费用。预检成功才可实跑。
- 看到 `setting up uid map` 或 `Operation not permitted` 时，说明当前执行层无法创建隔离命名空间。可在允许用户命名空间的沙箱主终端运行同一命令。在此环境中无法隔离时会停止。没有直接放开 Bash 或跳过验收的选项。

### 真实调用与预算

以下命令会计费。使用 Qwen 北京兼容端点 `https://maas.qianwenaiapi.com/compatible-mode/v1/chat/completions`，模型 `qwen3.8-flash`，推理档 low。请先确认当前账号、区域与价格。每百万 Token 按未缓存输入 0.8 元、命中输入 0.1 元、输出 2.7 元计。金额来自 usage 和上述价表。服务端实际扣款以供应商账单为准。

```bash
# 只跑第一题的四个系统，预留 4 元
python -m "$PILOT" live --pack "$PACK" --budget 4 --stop-after S-N05 --confirm-live

# 从上次已结算位置继续，三题累计上限 12 元。也可从空批次直接运行此行
python -m "$PILOT" live --pack "$PACK" --budget 12 --confirm-live

# 复查已有记录，重新导出，无模型调用
python -m "$PILOT" report --pack "$PACK"
```

首次需要发起真实试次时隐藏输入密钥。非交互环境可由沙箱密钥管理器仅给 live 命令注入 `TEA_PILOT_API_KEY`。不要把密钥写入命令行、题包或仓库。沙箱需允许主持进程通过 HTTPS 直接访问该端点。离线预检无法确认账号权限、余额或网络连通性。

每题轮换 TEA、Pi、DSH、MiniMax Code 的出场顺序。TEA 使用 AB。每试次最多 80 次请求、1200 秒、1 元。两道短题各 120 万累计 Token，长消息题 360 万。每题开始前剩余额度需覆盖四个系统。预算是本批累计上限，不读取旧批余额。三题最多 12 次试验、44 轮。首次交付失败即停止该试次。已经发生的失败费用保留。

### 恢复和导出

同一检出目录只维护一批。用相同版本重发 live 命令可跳过已核账的试次。已有完整报告但未写完结算记录时，先核对账本再补结算。若试次中断无完整报告、请求未结算、摘要不匹配或基础设施出错，停止并保留记录。不要删锁、换目录重跑或把未观测轮次计为失败。核账时从 `campaign.jsonl` 的 trial 字段定位 `runs/trials/<trial>/journal.jsonl` 和 `report.json`。

在 `eval-runs/local/pilot-v212/runs/campaigns/pilot/` 查看 `results.zip`。其中 `coverage.json` 给出覆盖状态，`trials.csv` 和 `rounds.csv` 记录交付，`usage.csv` 包含标题等辅助请求，`requests.csv` 用于分析任务请求。另有版本、费用、缓存和配对汇总。请只分享这一份 ZIP。原始工作区、回执、账本和题包均留在私有环境。模拟预检不写入真实试次表。

### 隔离与比较范围

计量由主持端串行处理。每轮 CLI 在独立 PID 与网络命名空间中启动，只能通过本地中继请求固定模型。可写目录限于试次临时空间，题内保留会话，题间重建。没有宿主仓库、其他题目或私有评分文件挂载。S-N05 的语义测试在另一断网进程中运行。隔离依赖 Linux 用户命名空间和宿主系统工具，建议使用专用、无其他敏感资料的工作机。与历史 Docker 校准分开报告。

## 离线预览

在仓库根目录用 Python 3.11+ 运行。每次选择新的输出目录。无需模型、密钥或私有题库。

```bash
python -m evals.control_round2.pilot S-N05 1 eval-runs/local/pilot/n05-1
python -m evals.control_round2.pilot S-L02 1 eval-runs/local/pilot/l02-1
python -m evals.control_round2.pilot D-P02 1 eval-runs/local/pilot/p02-1
python -m unittest discover -s tests/controlcode -p "test_control_round2_pilot*.py"
```

主持端保管完整 JSON。每轮仅向参评端交付当轮的 `prompt.txt`、`scope.json` 和 `workspace/` 副本。不得挂载本仓库、未来消息、私有评分材料或其他系统的产物。

后续轮次通过 `--previous` 指向参评端上一轮**验收通过后的完整工作区**。例如将 S-L02 首轮通过的工作区存入下列 accepted 目录后，预览第 2 轮。

```bash
python -m evals.control_round2.pilot S-L02 2 eval-runs/local/pilot/l02-2 --previous eval-runs/local/pilot/accepted/l02-1/workspace
```

预览入口只负责准备文件，沿用 v2.1.2 的写入范围提示。它不会验证上一轮成绩、运行模型、记账或判分。正式验收由主持端使用冻结的 v2.1.2 评分器完成。S-N05 需要隔离执行语义测试，仅凭公开样例或静态文件检查不能判通过。

## 用私有清单运行其他冻结 Dev 题

将主持端的 JSON 清单和原交接包保存在仓库之外。所有 campaign 子命令都支持同一组参数。以下命令只生成计划。

```bash
python -B -m evals.control_round2.pilot.campaign plan --pack "$PACK" --selection "$SELECTION"
```

清单包含 `version=dev-selection-v1`、冻结题库摘要 `pack`、判分核心摘要 `core` 以及有序 `cases`。每项记录 id、group、family、source、rounds、sha256 和 public_sha256。两个题目摘要分别取自原版载入后的完整对象和公开投放对象。清单不能提供可执行代码或替换题面。来源、轮数、内容、公开投影和就绪状态由冻结库核验。已完成的三道探索题不能重复纳入。

- 题序按清单固定，四系统逐题轮换。预算上限按每题四次计算。每次请求数、费用、时间和累计 Token 约束沿用原协议。每组开始前检查四系统剩余预留，首次任务失败终止该试次。
- setup、check、report 和后续获准运行的 live 都必须带同一份 `--selection` 和 `--pack`。省略清单会回到公开三题。新清单按摘要使用独立的预检回执和 campaign 目录，底层依赖共用，每个 trial 的账本与快照使用唯一目录。
- 不发布清单、投放文件、原始结果或明细。正式汇报先核对 coverage、版本、账本和系统顺序。原有 PRIMARY 排除边界与上下文压力题，按研究设计分别解读各组。不同后端分开报告。

## 单独复测新版 TEA

有冻结私有清单时，对 plan、setup、check、live、report 一致传入 `--tea-only`。该模式只安排 TEA，开启稳定轮次、稳定历史、批量读取提示与写后字节校验。使用独立的预检回执和 `tea-only-<清单摘要>` 账本。仓库入口共用上面的安装环境，私有单组便携包已单独携带 Python 依赖。

```bash
PILOT=evals.control_round2.pilot.campaign
python -B -m "$PILOT" plan --pack "$PACK" --selection "$SELECTION" --tea-only
python -B -m "$PILOT" setup --pack "$PACK" --selection "$SELECTION" --tea-only
python -B -m "$PILOT" check --pack "$PACK" --selection "$SELECTION" --tea-only
```

冻结版计量器要求全局上限至少容纳四份最大单题配额。Dev12 的全批预算上限为 12 元，每题开始前仅为 TEA 预留 1 元。以下第一条会计费，需已有预算授权。第二条仅在主持端离线比较两份完整结果。

```bash
python -B -m "$PILOT" live --pack "$PACK" --selection "$SELECTION" --tea-only --budget 12 --confirm-live
python -B -m evals.control_round2.pilot.compare "$NEW_RESULTS" --baseline "$FOUR_SYSTEM_RESULTS" > comparison.md
```

`versions.json` 记录候选开关。新增的六个操作计数写入 `rounds.csv`，缺失轮次留空。客户端自报计数仅供诊断。比较工具核对计划、价格、模型、TEA 账本和逐轮请求，按历史通过进度报告差异。[验收目标与口径](../../../docs/controlcode/round2-dev12.md)列出了需要单独检查的退步情形。带题号的对比报告保留在主持端。
