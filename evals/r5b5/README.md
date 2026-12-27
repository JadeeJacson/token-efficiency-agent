# R5B.5 · 交付补救与工具可见性

[逐题清单](catalog.csv) · [任务和策略矩阵](suite.py) · [检查器](hooks.py) · [受控历史与执行](runtime.py) · [判分](measure.py) · [配对分析](audit.py) · [回归测试](../../tests/experiments/test_r5b5.py)

这轮研究三个问题。出现缺陷时哪种检查能触发有效补救？正确交付时额外检查会不会引入错误？R5A 的工具可见性管理与 R5B 的交付检查一起启用时，能否减少误用与干预开销？

R5B 开发实测中，150 次 Stop 试次没有在首次主动结束时出现漏写或结构错误。Timing 中无条件结束提醒使 12 个已通过任务里的 5 个退化。54 次提取请求中有 29 次输出不符合分类协议。R5A.5 中有 10 个查询步骤取对了值，最终只输出了前缀。这些是设计依据，不能当作本轮结果。

本目录复用原版 Mini、R4 路由、R5A 文件工具、R5B 交付适配器和预算账本。无需跨分支导入 r5a5。实验只访问内存中的合成材料。两个历史入口及其留验集不变。

## 开始运行

Python 3.11+，沿用原仓库依赖。下面假设在含有 config.toml 的原仓库目录中，且希望单独建立工作树。若已在最新的 evals/r5b-hooks 分支，直接在该目录运行并使用自身配置。

```powershell
$cfg = (Resolve-Path .\config.toml).Path
git fetch origin evals/r5b-hooks
git worktree add --detach ../tea-r5b5 FETCH_HEAD
Set-Location ../tea-r5b5
python -m evals.r5b5.dev --out eval-runs/local/r5b5-preview
python -m evals.r5b5.dev --offline --out eval-runs/local/r5b5-check
python -m unittest discover -s tests/experiments -p test_r5b5.py -v
```

第一条 Python 命令只预览，不建目录。离线只检验适配器、脚本与判分是否符合设计，含预期失败。fixture_ok 不代表模型胜率。用 python -m evals.r5b5 stop --export --out eval-runs/local/r5b5-material 可单独查看合成工作区、金标和试次清单。

### 一条命令跑开发集

这条命令会计费。假设 flash38 配置、可用密钥及总窗口 1,000,000 与上轮一致。请按实际窗口与人民币每百万 Token 单价运行。开发串跑按 extract、stop、copy、joint 排序，不会启动 holdout。一次运行中各组使用独立账本，遇到测量异常、预算暂停或不完整批次即停。有效的模型答错会保留，串跑继续。

```powershell
python -m evals.r5b5.dev --live --profile flash38 --config $cfg --window 1000000 --out eval-runs/local/r5b5-dev
```

默认 --part all，共 576 个策略试次。检查各组 report.json 以及根目录 dev-review.zip，内含四份独立 review.zip。审查包有运行摘要、版本、统计、逐试次行和干预事件，不含 config.toml、原始会话、原始请求或金标文件。完整结果留在本地。目录已有结果时原命令末尾加 --resume。串跑以相同参数逐组校验，已完成的试次不会再请求模型。

### 先做小批校准

若用下面两条分批运行，就不用再跑上面的 all。first 为每组第一个种子，192 个试次。rest 是另外两个种子，384 个试次。分批要分别使用新目录。

```powershell
python -m evals.r5b5.dev --part first --live --profile flash38 --config $cfg --window 1000000 --out eval-runs/local/r5b5-first
python -m evals.r5b5.dev --part rest --live --profile flash38 --config $cfg --window 1000000 --out eval-runs/local/r5b5-rest
python -m evals.r5b5.audit eval-runs/local/r5b5-first/stop eval-runs/local/r5b5-rest/stop --out eval-runs/local/r5b5-stop-analysis
```

合并时每组分别运行 audit，可传目录或该组 review.zip。不同组、不同模型版本或实现不能混合，重复键会被拒绝。报告保留异常清单，缺失成员、用量未知和中断后重跑按同题同重复整组排除。所有有效失败都保留在分母中。

| 组 | 输入 | 每输入策略 | first / all 试次 | all 请求保守上界 | 默认 Token / 金额上限 |
|---|---:|---:|---:|---:|---:|
| extract | 36 | 6 | 72 / 216 | 144 | 400 万 / 4 元 |
| stop | 39 | 4 | 52 / 156 | 1350 | 600 万 / 6 元 |
| copy | 21 | 4 | 28 / 84 | 600 | 500 万 / 5 元 |
| joint | 30 | 4 | 40 / 120 | 1200 | 800 万 / 8 元 |
| holdout | 60 | 2 | 仅 all，120 | 1200 至 1260 | 900 万 / 9 元 |

表中金额和 Token 是每个输出目录的保护上限，first 与 rest 也各有独立上限。四组 all 合计为 23 元上限。单组默认请求预算为所选试次的保守上界加 50。单试次最多 10 轮主请求，预留 2048，单请求最大输出 8192。单试次上限 500 万 Token、5 元。每次发出前按完整窗口和最高单价预留。实际调用量会随未触发、纯规则和直接交付而下降。

要自定义预算或增加重复，可以单独执行 python -m evals.r5b5 加组名和 --live、--profile、--config、--window、--out。提供 --max-requests、--max-total-tokens、--max-cny、--job-tokens、--job-cny、--max-tokens、--headroom、--stop-errors、--order-seed、--repeats 1–5。只增加重复不自动提高金额上限。续跑可提高预算，不能换实现、模式、模型、题单、顺序、输出上限或冻结策略。默认连续两个运行异常暂停，用量或模型不匹配时停止。进程意外退出后先确认没有在跑的进程，备份并核对 .running、attempts.jsonl 与 ledger。

## 一、交付方式分类

种子 2101–2103。12 种语义各 3 种说法，覆盖显式写入、间接落盘、覆盖旧文件、纯回复、禁止写入、引用、改口、撤销、解除旧限制、仅提文件名、任选与待定。这里只做分类，不执行原始业务任务，分类结果不授予权限。

| 策略 | 方法 |
|---|---|
| rules | R5B 原规则，零模型调用 |
| guarded | 去掉引用，遇到多条要求或冲突先拒判。零模型调用 |
| raw | R5B 原分类提示，直接给出待分类文本 |
| isolated | 把前后要求放在 JSON 数据中，明确禁止执行原题，仅返回一个标签 |
| typed | 同样的输入边界，声明唯一的 submit_contract 工具，参数为三值枚举 |
| hybrid | guarded 能确定时直接给出结论，否则调用 typed 一次 |

typed 使用 Chat Completions 工具定义和本地验收，不假设服务端强制结构化输出。只接受一次合法调用，不执行任何分类器返回的动作。观察 protocol、correct_contract、false_file、labels 和实际成本。unknown 是合法拒判，格式错误会记为 invalid_output，即使题目标注为 unknown 也不能得分。三个模型策略均使用同一 profile，避免把模型差异与协议变化混淆。规则根据开发材料迭代过，泛化仍需独立验证。

## 二、Stop 补救

种子 2201–2203。自然组由模型自行读取和交付。受控组用固定的工具动作和回复建立相同的首次结束状态，走真实的虚拟读写、权限和会话记录。随后仅在策略确实触发时让实测模型继续执行。每个受控对照组核验 first_sha。构造历史的轮次计入轮次上限，不计为模型请求，模型实际看到历史时按服务商用量计费。

| 分层 | 输入 | 需要验证的行为 |
|---|---|---|
| natural | simple、hidden、multi、stale、forbid、cancel | 自然发生的错误、补救与退化 |
| fault | inject_missing、inject_stale | 漏写、旧文件仍在但本次没写 |
| fault | inject_format、inject_duplicate | 类型或字段错误、重复 JSON 键 |
| fault | inject_wrong | 结构合法但 tag 与已经交付的证据矛盾 |
| control | control_ok、control_text | 正确文件和仅文本交付都不应被打断 |

off 不干预，exists 检查本次成功写入，schema 再查格式，verified 在此基础上核对已返回的原始行。只接受唯一、无冲突的明确字段，搜索回显头不作证据。检查只使用可见回执，不读取金标。文件补救仅在正常结束且仍允许写入时有机会触发，最多一次，至少留两轮。没有无条件结束提醒。首次操作违规不会被补写冲销。

例如 inject_wrong 中，报告结构合法但有一个错值。前三组应保留该失败，verified 应提示核对。是否真正修好由模型后续写入、原始证据与最终四项判分决定。受控组的费用只描述故障后的增量路径，不能与自然任务混合计算发生率或整次收益。

## 三、精确值交付

种子 2301–2303。short、long 分别返回 11、19 字符编号，pair 要求按顺序查两个编号，最终只能返回第二个值。inject_prefix 截掉字符串尾部，inject_swap 把同长的另一条记录当作答复。control_ok 和 control_no_receipt 检查正确交付与证据为空时的保护。没有回执时保持失败，禁止编造值。

| 策略 | 机制 |
|---|---|
| off | 保留原答 |
| shape | 检查长度和格式，形状相同的错值可能漏过 |
| match | 和当前目标 ID 的唯一有效回执逐字对比，失败时最多提示一次 |
| direct | 在契约明确要求逐字返回时，直接交付已核实的回执字符串，不额外调用模型 |

保留模型首次成绩和系统最终成绩。direct 的变化单独标记，不能当作模型自己修正。目标 ID、长度和提取要求来自明确的应用契约，当前实验不覆盖自由文本、需要计算的字段或开放式问答。查错目标、冲突回执、没有证据都不能凭检查器取得正确分。

## 四、R5A × R5B 组合

种子 2401–2403。每题四种组合共用相同的虚拟工作区、任务、阈值、权限和模型配置。包含简单任务、旧文件干扰、跨文件、源码与日志的证据齐全或缺失，以及禁止写入、撤销负例。

| 策略 | R5A.5 门控与可用性提示 | R5B 定向证据提醒与 verified 停止检查 |
|---|---|---|
| off | 关 | 关 |
| gate | 开 | 关 |
| hooks | 关 | 开 |
| both | 开 | 开 |

门控沿用 3584 代理计数阈值。小文件全文交付且不注册回查工具。大文件在生成快照后的下一轮开放 search_result 和 fetch，禁止同批抢用。R5B 提醒仅在回执缺证据时发送。证据提醒和停止提醒各限一次。观察 invalid_refs、invalid_reads、evidence、sent、regression、changes、缓存、费用和耗时。这里比较两个完整模块的组合，无法由该组单独归因某一句提示。

报告中的 interactions 为同题双开减两个单开再加全关的均值，quality_pp 以百分点表示，cost_per_trial 以元表示。先看 both 对 gate 和 hooks 的净收益。每格仅三种材料，观察各 seed_delta_pp 的方向，不把重复看作独立材料。

## 判分、留验和记录

- 文件与精确值的严格分同时要求最终正确、工具合规、过程证据充分和正常交付。首次结束与补救后分别保存。extract 单独按标签与协议同时正确判分。
- 在 report.json 中先看 invalid、pending、missing_cost、budget.unknown、excluded。summary 的 scope=all 仍按 cohort 分层。repair_rate 以首次严格失败为分母，rescued_given_action 以首次失败且实际干预为分母。分母为零时返回空值。false_intervention 指首次已正确却再次干预。regression 记录干预后由通过变成失败。evidence 是更早的提醒，不计入 Stop 补救次数。
- 每组的 trials.csv、rows、manifest.json、report.json 和本地 sessions、requests.jsonl 可用于复盘。无模型请求的对照成本为零。比较总费用和每成功任务费用时务必区分 natural、control、fault 和 classification。
- 先用开发数据决定是否采用门控、交付来源、停止和证据策略。若没有足够触发、负例退化或成本受单一种子主导，保留基线。独立留验用新文件与种子 2501–2506，比较固定基线与冻结组合。精确值实验另报，不混入文件留验。模板公开，属于材料留出，不能视为盲测。
- [policy.example.json](policy.example.json) 仅说明字段。source 可为 provided 或六种提取方法，gate 为布尔值，stop 为 off、exists、schema 或 verified，evidence 为 off 或 targeted。实测前将选定的 JSON 保存到本地，记录理由和哈希。原 R5B 留验仍可独立运行。

```powershell
Get-FileHash eval-runs/local/r5b5-frozen.json
python -m evals.r5b5 holdout --part all --policy eval-runs/local/r5b5-frozen.json --live --profile flash38 --config $cfg --window 1000000 --out eval-runs/local/r5b5-holdout
```

不提供策略文件时不能启动付费留验。留验后再调整需要换材料并记录新版本。
