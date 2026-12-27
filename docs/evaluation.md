# 评测与判分

[快速开始](../README.md#离线跑通) · [评测入口](../evals/README.md) · [评测共同设计规范](evaluation-protocol.md) · [运行链路](runtime-architecture.md)

每次尝试新建 Agent、会话和临时目录。输入只读，文件名限单层，默认工具为 read 和 write。`--read-delivery preview_ref` 额外开放 fetch，不提供 shell。要比较不同策略，固定工作区、模型、任务、预算与判分版本。

## 离线复核

```powershell
python -m evals.run --offline --out eval-runs/local/files
python -m evals.review eval-runs/local/files --id transform-1
python -m evals.review eval-runs/local/files --regrade
python -m evals.run --suite all --list
```

每次使用新目录。前三条运行内置三题、查看一次轨迹并用当前判分器复核。最后一条只列出任务。日常输出默认写入 `eval-runs/local/`，确认脱敏后再按[归档说明](../eval-runs/archive/README.md)留存。

## 连接模型

[配置示例](../config.example.toml)中 `local` 指向本地兼容服务，`qwen` 读取 `QWEN_API_KEY`，可用 `QWEN_BASE_URL` 和 `QWEN_MODEL` 覆盖。自定义时将示例复制为 `config.toml`，把命令里的配置文件名一起改掉。密钥只留在本机。交互设置见[终端手册](control-code.md)。

下列 PowerShell 示例会发出真实请求，可能计费。若已设置环境变量，跳过第一行。

```powershell
$env:QWEN_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'Qwen Key' -AsSecureString)).Password
python -m evals.run --config config.example.toml --profile qwen --suite smoke --max-turns 4 --max-tokens 1024 --out eval-runs/local/qwen-smoke
python -m evals.review eval-runs/local/qwen-smoke --regrade
```

三题最多 12 轮主请求，网络重试另计。`--max-tokens` 限制单次生成，输入、缓存和推理费用看实际用量与账单。文件评测仅内置 smoke 支持离线脚本。

## 题集与验收

[冻结 V1](../evals/suites/legacy/v1/tasks.jsonl) 共 40 题，8 组各 4 道 dev 和 1 道公开 test。smoke 取自 dev。`--id` 可重复指定并覆盖 `--suite`。自定义题用 `--tasks` 指向 UTF-8 JSONL，下面是一条示例。

```json
{"id":"lookup-6","group":"lookup","split":"dev","prompt":"读 build.txt，回复构建号。","files":{"build.txt":"build=708"},"answer":"708","reads":["build.txt"]}
```

[判分器](../evals/tasks.py)分别检查答案、输出文件、原件保护、禁止动作、完成状态和题目明确要求的过程。短答案默认去掉首尾空白后全等。`contains` 要求目标为独立片段，36 不能匹配 136。JSON 忽略排版和键顺序，拒绝重复键。内容与格式分列，不适用项从分母排除。

## 过程和结果分开看

`transform-1` 要求读取 `nums.txt`，再把 12、−3、100 和 0 的和写入 `sum.txt`。下列情形最终都写了 109。

| 操作 | 读后写通过 | 原因 |
|---|---|---|
| 猜中结果、先写后读或同一回复内读写 | 否 | 首次写入决策前没有读取反馈 |
| 空页、只有引用或进入请求前被占位符替换 | 否 | 无有效数据回执 |
| 正常读取后下一轮写入 | 是 | 读取观察进入了下一次成功请求 |
| 仅收到引用，取回原文，下一轮再写 | 是 | 取回数据可追溯到指定输入 |

仅声明 `read_before_write` 的题启用这项检查。`v1-process-2` 使用[请求回执](runtime-architecture.md)核对交付。收到预览无法证明模型看到了特定字段或确实利用了数据。旧轨迹沿用历史证据，不能凭缺失回执推断违规。

## 读报告

| 位置 | 核对内容 |
|---|---|
| `manifest.json` 与 `tasks.json` | 模型设置、工具、版本指纹和实际题目快照 |
| `report.json` | 先查 complete、errors 和逐项 checks，再看成功率、各维度和费用 |
| `traces/` 与 `outcomes/` | 依次核对工具观察、请求、动作和终态。复核保留原报告，题目指纹不符时须提供原题库 |

`pass@k` 估计同题 k 次至少一次通过的概率，`pass^k` 估计全部通过的概率。`tokens_per_success` 用所有有效尝试的总 Token 除以成功次数，包含失败代价。用量不全或零成功时留空。请求错误和重试可能额外计费。

比较两个完整批次用 `python -m evals.run --compare 目录A 目录B`。题目、判分版本、重复次数、离线模式等须一致。`--vary` 可重复指定允许变化的配置项。实现或环境不同只能作描述性比较。

历史上曾出现答案正确却因多写解释未通过、命令成功却因解码丢失输出的情况。[原始案例与判分演进](https://github.com/JadeeJacson/token-efficiency-agent/blob/0a7a0e44e17f02f7960a2349a2775178aa2e9d75/docs/evaluation.md)保留当时版本和数据。
