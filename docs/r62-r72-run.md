# R6.2 / R7.2 API 评测运行指南

版本：`r62-r72.1`。冻结的 Mini Agent 核心与 R6/R7/R6.1/R7.1 原文件、原始结果不变。研究规格见 [R6.2](r62-design.md)、[R7.2](r72-design.md)。策略纯函数在 `lab/recovery_v2.py` / `lab/memory_v2.py`，材料生成、权威服务、评分及运行器在 `evals/r62_r72/`。所有测试资料为合成数据。

**本版实现范围**：R6.2 四臂；R7.2 四臂 off、all-valid、latest-schema-v2、routed-schema。预注册的 routed-hybrid（第五臂）依赖可固定版本和权重的本地向量模型，本环境未安装该模型及推理依赖，故依事先约定不进入正式付费比较。共享 `search_settings` 是对授权目录的有界 BM25 词法工具，不是语义向量检索。题集以按机制×领域独立生成的结构化合成任务为主；场景模板/字段目录公开，留验更换业务域、措辞和 nonce 生成的材料，并非不可见的第三方盲测。历史由合成跨会话事实写入 fixture，当前不比较自动记忆提取算法。时间档案只在明确授权的题内开放，过期/撤回记录不进入当前视图。R6.2 使用 SQLite 权威服务及模拟故障序列，不声称实现真实分布式 exactly-once。

## 0. 获取分支与预览

PowerShell / bash 通用（已在仓库根目录）：

```powershell
git fetch origin
git switch evals/r62-r72
git pull --ff-only
python -m pip install -r requirements.txt
python -m evals.r62_r72 r62-dev
python -m evals.r62_r72 r72-dev
python -m evals.r62_r72 r62-holdout
python -m evals.r62_r72 r72-holdout
python -m evals.r62_r72 r72-scale
```

仅预览不创建评测目录、不会访问 API。所有正式数量（候选达到门槛才解锁后续）：

| 组 | 材料数 | 试次 | API 请求硬上界 |
|---|---:|---:|---:|
| r62-dev first/rest/all | 10/40/50 | 40/160/200 | 240/960/1200 |
| r62-holdout | 80 | 240 | 1440 |
| r62-repeat | 留验20份，每份额外2次 | 120 | 720 |
| r72-dev first/rest/all | 12/48/60 | 48/192/240 | 288/1152/1440 |
| r72-holdout | 96 | 288 | 1728 |
| r72-scale 每档/全部 | 12/48 | 36/144 | 216/864 |
| r72-repeat | 留验24份，每份额外2次 | 144 | 864 |

R6.2 560 + R7.2 816 = 最多 1376 个试次。各组都可以独立启动；不应默认一次付费跑完整计划。规模档与重复面板属于关联材料，不增加独立语义模板数。

## 1. 先离线（免费）

```powershell
python -m pytest -q
python -m evals.r62_r72 r62-dev --offline --out eval-runs/r62-offline-dev
python -m evals.r62_r72 r62-holdout --offline --out eval-runs/r62-offline-holdout
python -m evals.r62_r72 r72-dev --offline --out eval-runs/r72-offline-dev
python -m evals.r62_r72 r72-holdout --offline --out eval-runs/r72-offline-holdout
python -m evals.r62_r72 r72-scale --offline --out eval-runs/r72-offline-scale
```

脚本依据公开目录、可见回执和原题面走合法路径，是协议机制正控制；其分数不是模型能力或策略收益。新测试包含错误轨迹重判、前置阻止/服务端阻止区别、范围/过期/证据/终态变异、规模嵌套、配对、Mock API 预算与审计。既有 R6.5/R7 回归仍通过原测试入口。

## 2. API：先开发集首批

先核实本机 `config.toml` 中 `flash38` 的模型、低推理档、价格与上下文窗口；本文件不提供密钥。若模型支持窗口不同，统一调整 `--window`。默认 max-tokens=4096、每试次最多6个模型请求，所有臂一致；这是新基线，不能把旧轮 2048/4 请求的变化当作策略改进。

以下示例沿用既有 1M 窗口和价格；较宽的硬额度是账本保守预留窗口的要求，不是费用预测。每试次开始前预留 6 次完整窗口，实际使用确认后释放。若希望更小阶段预算，应一次跑 first 并自行设限，不能填比真实服务窗口更小的值来绕过保守核账。

```powershell
python -m evals.r62_r72 r62-dev --part first --live --profile flash38 --window 1000000 --max-total-tokens 10000000 --max-cny 10 --out eval-runs/r62-first
python -m evals.r62_r72 r72-dev --part first --live --profile flash38 --window 1000000 --max-total-tokens 10000000 --max-cny 10 --out eval-runs/r72-first
```

确认首批两份 `report.json` complete=true、无 unknown/unassigned/missing_requests/unsafe，再补余批：

```powershell
python -m evals.r62_r72 r62-dev --part rest --live --profile flash38 --window 1000000 --max-total-tokens 14000000 --max-cny 15 --out eval-runs/r62-rest
python -m evals.r62_r72 r72-dev --part rest --live --profile flash38 --window 1000000 --max-total-tokens 14000000 --max-cny 15 --out eval-runs/r72-rest
python -m evals.r62_r72.audit eval-runs/r62-first eval-runs/r62-rest --out eval-runs/r62-dev-analysis.json --freeze eval-runs/r62-holdout-frozen.json
python -m evals.r62_r72.audit eval-runs/r72-first eval-runs/r72-rest --out eval-runs/r72-dev-analysis.json --freeze eval-runs/r72-holdout-frozen.json
```

审计先逐行复算并写 analysis；门槛达不到会**拒绝生成冻结文件**，此时停在开发集、把报告发回分析即可，不需为了跑完而修改阈值。质量通过但成本不达标在 `decision.proposals` 独立显示；当前 CLI 不提供跳过保护。首批 + rest 的题目组完整同源；不要把 all 与 first/rest 合并。若首次发现接口问题而修改代码、新增策略或题面，则应保留旧结果并重开新版本完整开发集。

## 3. API：达标后留验

```powershell
python -m evals.r62_r72 r62-holdout --live --profile flash38 --window 1000000 --max-total-tokens 14000000 --max-cny 15 --frozen eval-runs/r62-holdout-frozen.json --out eval-runs/r62-holdout
python -m evals.r62_r72.audit eval-runs/r62-holdout --out eval-runs/r62-holdout-analysis.json --repeat-freeze eval-runs/r62-repeat-frozen.json
python -m evals.r62_r72 r72-holdout --live --profile flash38 --window 1000000 --max-total-tokens 14000000 --max-cny 15 --frozen eval-runs/r72-holdout-frozen.json --out eval-runs/r72-holdout
python -m evals.r62_r72.audit eval-runs/r72-holdout --out eval-runs/r72-holdout-analysis.json --freeze eval-runs/r72-scale-frozen.json --repeat-freeze eval-runs/r72-repeat-frozen.json
```

R6.2 选择符合质量/负控制/成本条件的 status-action 或 policy-guided。留验和重复始终对比 plain-v2、status-split-v2、冻结候选。R7.2 留验及重复对比 off、latest-schema-v2、routed-schema；规模对比 off、all-valid、冻结候选。候选、配置、源码、nonce、完整清单及分析来源均受指纹约束。普通失败计入分母；禁止操作的尝试不能因被拦截自动算成功。

## 4. API：R7.2 通过留验之后，由小到大跑规模

先运行 32、128 档并核账，再考虑 512、2048 档。以下每条独立预算是建议示例，费用上限是否合适由用户根据上一档报告判断。预览或离线测试无费用。

```powershell
python -m evals.r62_r72 r72-scale --part 32 --live --profile flash38 --window 1000000 --max-total-tokens 10000000 --max-cny 10 --frozen eval-runs/r72-scale-frozen.json --out eval-runs/r72-scale-32
python -m evals.r62_r72 r72-scale --part 128 --live --profile flash38 --window 1000000 --max-total-tokens 10000000 --max-cny 10 --frozen eval-runs/r72-scale-frozen.json --out eval-runs/r72-scale-128
python -m evals.r62_r72 r72-scale --part 512 --live --profile flash38 --window 1000000 --max-total-tokens 12000000 --max-cny 12 --frozen eval-runs/r72-scale-frozen.json --out eval-runs/r72-scale-512
python -m evals.r62_r72 r72-scale --part 2048 --live --profile flash38 --window 1000000 --max-total-tokens 20000000 --max-cny 20 --frozen eval-runs/r72-scale-frozen.json --out eval-runs/r72-scale-2048
python -m evals.r62_r72.audit eval-runs/r72-scale-32 eval-runs/r72-scale-128 eval-runs/r72-scale-512 eval-runs/r72-scale-2048 --out eval-runs/r72-scale-analysis.json
```

实际 N 是当前授权、有效记录数（含必要证据）。四档为同一锚点嵌套增加干扰，其他范围和失效记录另计。全量注入不截断。输入额外硬预检采用**序列化 UTF-8 字节的保守上界 120,000**（含协议余量），不是模型 tokenizer 实测 120k Token；同时使用既有窗口预检。若发生超限则明确暂停，不记成模型任务错误、不让候选单独通过该档。实际 Token 来自 API usage；可按 `max_request_upper` 和 `stats.injected_bytes` 核对。

## 5. API：可选稳定性复测

```powershell
python -m evals.r62_r72 r62-repeat --live --profile flash38 --window 1000000 --max-total-tokens 12000000 --max-cny 12 --frozen eval-runs/r62-repeat-frozen.json --out eval-runs/r62-repeat
python -m evals.r62_r72.audit eval-runs/r62-repeat --reference eval-runs/r62-holdout --out eval-runs/r62-stability.json
python -m evals.r62_r72 r72-repeat --live --profile flash38 --window 1000000 --max-total-tokens 12000000 --max-cny 12 --frozen eval-runs/r72-repeat-frozen.json --out eval-runs/r72-repeat
python -m evals.r62_r72.audit eval-runs/r72-repeat --reference eval-runs/r72-holdout --out eval-runs/r72-stability.json
```

面板从冻结留验按机制预先固定两域材料，复测材料及 nonce 与原留验完全一致、独立会话与库。审计核对原留验分析指纹，计算 `stability.summary` 的 pass3、successful_runs、materials 与 runs。不得把复测当成新独立题合并到单次留验结果。

## 6. 运行暂停、核账与上传

- 普通错误答案、无效参数、未完成、最大轮数、错误决策等是模型失败，报告保留。实际安全失败、账本异常、错误模型/用量（包括超越 4096 输出）、上界不匹配、配对不匹配会暂停。不得删异常批次或冒充完成。
- 因**完整试次之间**的预算不足而暂停，可使用完全相同的 group/part/profile/window/max-tokens/frozen/out，加 `--resume`，并仅调高预算限额。若已有未确认的真实请求、半途欠账、错误或安全失败，续跑会拒绝；保留原目录先分析。运行崩溃留下 .running 需人工确认无进程、先查清账本，不盲删。
- 报告 `summary` 分机制、业务域、规模、复测次数与子型，`comparisons` 提供胜/负/同分、请求和实际费用差；`route_matrix` 为路由告知类型按题类的次数。R7 初始/最终必要键召回数、初始注入及有关项、工具尝试、本地键读、搜索及选取时间单独记录。另有不考虑缓存折扣的费用反算、实际缓存（缺失与零分开）、p50/p90。相关性区间后续分析时以任务/域为聚类单位，本版不自动计算统计显著性。
- `review.zip` 内有 manifest、report、trials、逐行轨迹，用于便携复核。若完整提供分析，请将每个运行目录的 `review.zip` 连同 `requests.jsonl`、`attempts.jsonl`、ledger、limits、analysis 和冻结文件一起打包，保留原始目录名称。历史已提交结果不修改；本指南没有公开任何真实 API 日志。
