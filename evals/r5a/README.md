# R5A · 工具加载、发现和缓存

[258 条题目配置](catalog.csv) · [题目生成器](suite.py) · [逐组设计、证据和判分](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/docs/r5a-design.md) · [运行时](runtime.py) · [判分器](measure.py)

在仓库根目录使用 Python 3.11+。沿用原项目依赖、config.toml、密钥环境变量、Mini 主循环和 R3 预算账本。R5A 只读 R4 的冻结策略。模型操作的都是虚拟文件和模拟只读目录，不会运行输入中的 Python，不接触真实业务服务。原始请求和会话保存在本机。

## 先跑这一批

先检查是否位于 evals/scale-r2-r3 分支。以下命令不调用付费 API。预览不建目录，导出含合成输入和判分金标，请勿把导出目录注册为工具工作区。

```powershell
python -m evals.r5a micro
python -m evals.r5a micro --part all --export --out eval-runs/local/r5a-material
python -m evals.r5a micro --offline --out eval-runs/local/r5a-check
python -m evals.r5a rank --part all --out eval-runs/local/r5a-rank
python -m unittest discover -s tests/experiments -p test_r5a.py -v
```

下面一条会真实计费。仅当 flash38 的服务端总窗口仍是 1,000,000 时照抄。窗口有变化时按服务商实际限制填写。确认 profile 已配置 input、cached、output 三种人民币每百万 Token 单价。阶梯价按覆盖本批的最高档预留。默认不用流式，不自动换模型。

```powershell
python -m evals.r5a micro --part first --live --profile flash38 --window 1000000 --out eval-runs/local/r5a-micro-first
```

先看 34 次的 report.json。检查 pending、invalid、missing_cost、budget.unknown、budget.interrupted_jobs 应为空，核实 limits 和失败题。看 rows 中 D 在小文件全程两个工具，大文件首读后增至四个。E 与 E_copy 的可见定义应一致。若任务失败先留存记录，避免只补成功样本。确认后再跑 rest。

## 批次与上限

默认 first 仅首个材料种子，rest 为其余种子，all 为两者全集。每个输出目录独立记账。下表以默认一次重复和所有策略计算。金额为安全上限，非费用估计。原生接口另计服务商可能收取的工具费用。

| 组 | 题目配置 | first / rest 试次 | all 试次 | 每个试次最多模型请求 | first Token / 人民币上限 |
|---|---:|---:|---:|---:|---:|
| micro | 18 | 34 / 68 | 102 | 12 | 600 万 / 6 元 |
| route | 48 | 64 / 128 | 192 | 12 | 1000 万 / 10 元 |
| discover | 120 | 320 / 640 | 960 | 8 或 16 | 2200 万 / 22 元 |
| cache | 24 | 32 / 64 | 96 | 18 | 2400 万 / 24 元 |
| native 可选 | 24 | 16 / 32 | 48 | 18 | 2400 万 / 24 元 |
| holdout | 24 | 4×2 / 20×2 | 48 | 36 | 1200 万 / 12 元 |

每组 rest 默认总 Token 和金额上限为表中两倍，all 三倍。总请求上限自动按所选任务轮数之和加 50 计算。单次请求输出 8192，额外预留 2048。每个试次最多 80 个工具动作、500 万 Token、5 元。每次发送前先预留整个窗口和输出金额，收到有效用量后退还差额，预留时忽略缓存折扣。遇到大窗口或高单价导致单次预留超过上限时会拒绝启动。所有金额依赖配置的报价和服务端用量，仅为本地控制。

可显式设置 --max-requests、--max-total-tokens、--max-cny、--job-tokens、--job-cny、--max-tokens、--headroom、--stop-errors。默认连续两个运行错误暂停，预算不足、模型或用量异常会停止。缺缓存明细时费用留空。预算暂停可提高预算后续跑，不能用 --resume 改任务集、模型、窗口、输出上限、实现或策略。

## 分阶段实测

以下是分开的付费命令，按阶段检查。通用参数写在每行便于逐条复制。first 和 rest 要保持相同的实现、价格、档位和参数。

```powershell
python -m evals.r5a micro --part rest --live --profile flash38 --window 1000000 --out eval-runs/local/r5a-micro-rest
python -m evals.r5a.audit eval-runs/local/r5a-micro-first eval-runs/local/r5a-micro-rest --out eval-runs/local/r5a-micro-analysis
python -m evals.r5a route --part first --live --profile flash38 --window 1000000 --out eval-runs/local/r5a-route-first
python -m evals.r5a route --part rest --live --profile flash38 --window 1000000 --out eval-runs/local/r5a-route-rest
```

工具发现建议先用 16、64 两档的 64 次校准。若保留这四个策略，以下三条已覆盖它们的全部种子和五个规模。先核实端点能否一次声明 128 或 256 个工具，超限档单独处理。

```powershell
python -m evals.r5a discover --sizes 16 64 --methods eager core bm25 hybrid --part first --live --profile flash38 --window 1000000 --out eval-runs/local/r5a-d-mid-first
python -m evals.r5a discover --sizes 16 64 --methods eager core bm25 hybrid --part rest --live --profile flash38 --window 1000000 --out eval-runs/local/r5a-d-mid-rest
python -m evals.r5a discover --sizes 4 128 256 --methods eager core bm25 hybrid --part all --live --profile flash38 --window 1000000 --out eval-runs/local/r5a-d-other
```

如果要完整比较八组，第一次就去掉上述三条命令的 --methods 及其取值。也可在全新一轮仅用 discover --part all，避免对同一批重复计费。未传 --sizes 默认五档。若端点不支持全量注册，单独对该档运行 --sizes 256 --methods bm25 keyword tfidf hierarchy semantic hybrid，以 bm25 为参照。记录端点限制，不把未运行的 eager 计成模型失败。

默认 semantic 使用透明的词典概念向量，hybrid 融合词法和同一向量。可选安装支持 local_files_only 的 sentence-transformers，向 rank 和 discover 均传 --embedding-dir 本地模型目录，切换到本地 CPU 句向量。无自动下载，无远程 embedding，加载失败不会自动回退。权重目录指纹、包版本写入清单。可选编码器的本地耗时计入整次延迟，和默认版本分开分析。

```powershell
python -m evals.r5a cache --part first --live --profile flash38 --window 1000000 --out eval-runs/local/r5a-cache-first
python -m evals.r5a cache --part rest --live --profile flash38 --window 1000000 --out eval-runs/local/r5a-cache-rest
```

检查预热是否真有命中。若 warm 为 false 或 null，保留成本样本，不能据此断言已热前缀失效。原生组另选明确支持 Responses 的命名空间和托管 tool_search 的 profile，base_url 为 API 根地址，不填 enable_thinking。以下 responses_profile 是示例名称，需要单独配置，不能假定 flash38 支持。先确认最高报价、窗口和额外工具计费，再按实际额度设置上限。该组只与同端点的 responses_static 比。

```powershell
python -m evals.r5a native --part first --offline --out eval-runs/local/r5a-native-check
python -m evals.r5a native --part first --live --profile responses_profile --window 128000 --out eval-runs/local/r5a-native-first
```

## 冻结后留验

从开发组选择 router、load、ranker、top_k，写入一份新 JSON，记录选择理由和哈希。示例仅展示格式，未声称最优。留验 6 个独立种子，建议冻结后一次跑完。公开题目不能保证盲测。不要根据 first 的留验分更改策略继续合并。

```powershell
Copy-Item evals/r5a/policy.example.json eval-runs/local/r5a-policy.json
Get-FileHash eval-runs/local/r5a-policy.json
python -m evals.r5a holdout --part all --policy eval-runs/local/r5a-policy.json --live --profile flash38 --window 1000000 --out eval-runs/local/r5a-holdout
```

## 续跑和复盘

同一命令末尾加 --resume 并指向原 --out。每次新运行使用尚不存在的目录。正常中断以整条试次为边界，已发送请求仍记账。已写入的错误行保留。进程硬退出后如有 .running，确认旧进程已停止、备份现场并核对账本后再处理。--repeats 支持 1 到 5，改变时要在新目录开新实验。增加重复不会自动扩大金额和 Token 上限。

- manifest.json、tasks.json 保存配置、源码指纹、题面、输入和标准答案。--export 还写出 catalog.json 与 histories.json。
- report.json 汇总分组、配对和中断。trials.csv 每次一行。rows 中 turns_used 为逐请求用量与定义变化，diagnostics 为发现、选择和过程指标。
- review.zip 只含清单、汇总、逐题表和结果行，供私下复盘。原始 requests.jsonl、sessions、账本和题目留在本地。review.zip 仍有配置摘要和环境信息，公开前另做审查。
- python -m evals.r5a.audit 支持多个同组运行目录或 review.zip，拒绝重复键、跨配置及有未结算请求的批次。analysis.json 报告质量百分点、费用节省率、配对耗时差和双方均命中的数量。不要把同一题的重复当成独立样本。
