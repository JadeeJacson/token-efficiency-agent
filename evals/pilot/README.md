# Pilot88 第一轮运行指南

基于 token-efficiency-agent 的 46aace9，按审阅稿 v0.2 保留 M01–M20 的 88 个编号。开发集版本为 `pilot88-dev.2`。适合先找容易失败的任务、无效的策略和昂贵的调用，再决定哪些点值得扩题。样本很少，未设独立留出集，不能据此宣布某种策略更优。

## 1　准备环境

从包含本次修改的 Git 分支进入仓库根目录。Windows 建议用短路径，如 `D:\agent`，Python 3.11 或更高版本。检查[题面审计、调用路径与规模建议](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/docs/pilot88-audit.md)。旧版开发集的结果可保留，不能跨版本续跑或合并统计。

先查运行计划和离线结果，不会请求 API。

```powershell
python -m pip install -r requirements.txt
python -m evals.pilot --strong-profile max38
python -m evals.pilot.audit --seed 1
python -m pytest -q tests/evaluation/test_pilot.py tests/evaluation/test_pilot_audit.py
python -m evals.pilot --offline --out eval-runs/local/pilot-check
```

离线运行应看到 443 个计划单元落盘。52 个单元是 26 个评测点的独立机制检查，每点两种情形，预期状态为 `verified`。另 391 个单元用脚本进行链路回放，预期状态为 `replayed`，`passed` 留空。回放会故意制造临时失败和错误交付，不含模型成绩。旧目录受保护，重跑请换新目录。

## 2　接入自己的 API

示例沿用仓库已有的 `flash38`、`max38`。二者读取环境变量 `DASHSCOPE_API_KEY`，可用 `DASHSCOPE_BASE_URL` 覆盖地址。程序不会自动加载 .env。先核对自己的账号、地址、模型名、思考参数与价格。密钥只放在本地环境。已有自己的 config.toml 可以把命令中的配置文件名与 profile 改为对应值。仓库的 `qwen` 使用 `QWEN_API_KEY`，其思考档位默认值也不同。

**建议先用一小笔预算核对接口。** 下例取同策略双跑的第一题，共两个试次，每次上限 8 次请求。第二次请求前仍要等工具执行。运行后检查 `trials.csv` 的 `status`、`input`、`output`、`cached` 以及 `rows` 的 `returned_models`。有 4xx、空回复或协议错误就先查配置，再换新目录复跑。

```powershell
python -m evals.pilot --live --config config.example.toml --profile flash38 --points M19.06 --case 0 --max-requests 16 --out eval-runs/local/connect
```

**首轮全点安排**。只有在可用额度足够时运行。示例是不启用显式缓存、使用两个模型的配置。

```powershell
python -m evals.pilot --live --config config.example.toml --profile flash38 --strong-profile max38 --max-requests 3046 --out eval-runs/local/pilot-dev2-r1
```

| 情形 | 实时模型试次 | 实时请求保守上界 | 另行处理 |
|---|---:|---:|---|
| 只传 flash38 | 377 | 3034 | 8 个强模型试次、4 个显式缓存试次、2 条原生 Batch |
| flash38 加 max38 | 385 | 3046 | 4 个显式缓存试次、2 条原生 Batch |
| 另加 `--explicit-cache` | 389 | 3064 | 2 条原生 Batch |

以上均为 seed 1，每个输入每种策略只跑一次，另有 52 条离线检查。强模型仅用于 M01.02 和 M01.03。使用强模型需要两份实际模型名不同的配置。每个模型请求最多生成 2048 个 Token，普通任务共享 8 轮上限，直接作答的 M01、M10.01、M10.03 只用一轮主模型。辅助筛选、摘要、子任务独立计入总请求，批量任务另算。请求上界不等于价格上界，计费取决于实际输入、输出、模型与服务。

**预算有限时有两种做法。**

- 先集中看编辑、输出处理、分页提示和自然波动。这四点共有 10 个输入、36 个试次。使用独立目录以免同全量结果混用。
- 也可以保留全量命令，把首次 `--max-requests` 调低，如 100，跑到额度不足自动停。后续用同一命令、同一目录，加 `--resume` 并调高累计额度。已完成的运行不会再次请求。此时前一部分数据按编号靠前，不能看成全体的随机样本。

```powershell
python -m evals.pilot --live --config config.example.toml --profile flash38 --points M04.03 M05.02 M05.06 M19.06 --max-requests 288 --out eval-runs/local/focus
```

额度是同一输出目录累计的请求尝试数。每次发出前先占额度，网络失败也计数。剩余额度覆盖不了下一试次的最坏情形时就暂停，可能留有余额。若强制中断，未落盘的试次从头再做，前次未归属请求仍会计数。不要让多个进程写同一目录。续跑会核对代码、任务、配置指纹、价格、种子与运行计划。更换模型或修改题集请开新目录。

## 3　哪些项目要单独做

- M01.04 的实时对照会随全量运行。原生 Batch 只生成 `batch-input.jsonl`，没有自动上传、轮询和扣费。文件只有独立的无工具请求。按服务支持的方式提交，另存任务起止时间、计费和失败清单。下载完整输出后按下面的命令独立评分。程序按 custom_id 对齐，拒绝缺失、重复、未知或模型不符的结果，生成 batch-results.json 并刷新复盘包，原 report 中的导出标志保留。对照时还需核实服务返回的模型与价格。
- M10.03 只有确认端点接受 cache_control 后才加 `--explicit-cache`。可以单独跑 `--points M10.03 --repeat 3 --explicit-cache`，先用同参数预览额度。对比需要分别看预热和后续调用，服务未返回命中数时不能直接解释成未命中。M10.01 仅改变静态资料与动态问题的顺序，不能保证隔离服务端已有的缓存。
- 配置样例未给 max38 的单价。费用只在返回模型可核对、基础价格与用量齐全时估算。显式缓存或缓存写入未计价时留空。按本地合同把每百万 Token 的 input、cached、output 记录在自己配置的对应 prices 节中。未调用试次、缺失成本、零命中与零次通过是不同状态。

```powershell
python -m evals.pilot --collect .\batch-return.jsonl --out eval-runs/local/pilot-dev2-r1
```

可核对服务文档中的[上下文缓存](https://help.aliyun.com/zh/model-studio/context-cache)和[批量推理接口](https://help.aliyun.com/zh/model-studio/batch-interfaces-compatible-with-openai)。

## 4　看结果与传回复盘

首轮请检查自己选定的输出目录。优先回传检查过的 **review.zip**，其中包含以下四类文件和可选的批次摘要。无需上传配置、密钥、原始对话或整个仓库。

| 文件 | 关注内容 |
|---|---|
| report.json | planned、completed、pending、skipped、request_errors、api_attempts、unassigned_attempts，按策略的 summary，同题差值 pairs，四组交互 interactions |
| trials.csv | Excel 可读，每行一个单元。按 status、primary、point 筛选。Token 缺失留空。trace 与 outcome 两列是本地定位线索 |
| rows/*.json | 逐项检查、工具顺序与状态、每类请求数和 Token、证据首次出现轮次、写入前可见性、压缩后保留的标记等 |
| manifest.json | 实现与题集指纹、版本、运行环境、模型名、端点摘要、价格、种子、计划与各策略配置 |

`complete` 仅表示计划的每项有记录，跳过项与导出项也有记录。检查 `skipped` 和错误数。退出码 1 表示离线机制不符、脚本错误或参数错误，2 可表示预算暂停、未完或运行错误。三次连续运行错误默认暂停，已记录的错误会保留，不会被续跑改写。只解析成功的协议与授权动作可以进入正常工具流程。

本地另存 attempts.jsonl、requests.jsonl、traces、outcomes、tasks.json 及部分 SQLite 数据库。请求账本会保留模型看到的消息、工具定义及解析后的回复。题库含验收答案，不能加入提示。复盘包没有这些原文件，仍有模型名、环境版本、错误类型和合成任务标记，发送前请核对内容。更深入的失败分析可以按 key 在本地定位，再决定是否分享对应的脱敏片段。

## 5　怎样读第一轮

1. 先排查鉴权、API 参数、超限和解析错误，再看 M19.06 的 twin_a、twin_b。在完全相同的任务和请求条件下，答案也可能波动。看到个别翻转先做重复验证。
2. 对同一题的候选和对照看 `pass_delta`。+1 表示救回原失败，−1 表示引入新失败。费用差为候选减对照。每成功一次的费用按组内全部已知费用除以成功数计算，失败请求包含在分子。多轮任一通过与全部通过只在重复完整的情况下计算。
3. 先看终态，后看轨迹。文件类独立核对内容、额外改动和权限。JSON 拒绝多余键、重复键和类型混淆，编辑题按原文逐字比对。多阶段还检查早期回答。报告把临时失败、未交文件、错误内容、未按格式与到达上限区分开。错误归类是排查入口。
4. `visible_complete` 是关键字符串曾在主模型非助手消息里出现，不证明理解、采用或因果关系。压缩保留率按截至该次已有的标记计算，不能用来给完整语义或幻觉率打分。M20.01 交互量为组合 − 批读 − 投影 + 对照，先看四组是否全部通过。
5. M20.04 用 `--time-ms` 指定单任务耗时线，默认 30000。可另外传 `--cost-cny 0.05` 单独观察在已知费用线内通过的数量。两项都是事后计算，均不限制服务计费或中途停止模型。并行时累计请求耗时可能高于任务耗时。
6. 定向加测可用 `--points M05 M19.06 --case 0 --repeat 3 --seed 1 --order-seed 42`。case 从 0 开始。seed 固定题目中的合成值，order-seed 只影响同题策略顺序，repeat 重复相同题目，不会锁定服务端采样。换种子或改措辞不等于独立新题。尽量按模板和原始任务分组。

## 6　代码位置与边界

| 文件 | 作用 |
|---|---|
| evals/pilot/catalog.json | 88 项与候选名称，metric 为研究目标，部分需后续扩题或手工复盘 |
| evals/pilot/cases.py | 生成开发题、输入文件、判分用答案与探针标记，public_task 隔离判分信息 |
| evals/pilot/runtime.py、strategies.py | 在 Lab 的 Experiment 上增补策略，复用原主循环与虚拟工作区 |
| evals/pilot/probes.py | 独立机制检查。临时工作区内核验，也包含简化状态机、故障注入与固定子进程 |
| evals/pilot/client.py | 模型路由、累计请求配额、非流式 HTTP、脚本替身。真实请求依旧走原有 httpx 客户端 |
| evals/pilot/measure.py、__main__.py | 独立验收、配对、汇总、续跑、批次回收与复盘包 |
| evals/engine.py | 增加可选 factory，默认仍走原 Experiment。核心 Agent、旧题集与原始报告均保留 |

[逐项查看全部 88 个编号、场景和策略](CATALOG.md)。每个编号先覆盖一个可执行的核心对照或机制检查。审阅稿列出的其他候选、完整生产环境以及统计推断需要后续单独验证。
