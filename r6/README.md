# R6 dev.2 · 中断后先查一次，值得吗？

[规划和 R5B.5 依据](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/docs/r6-plan.md) · [16 个开发题面](catalog.csv) · [独立材料](suite.py) · [评分](grade.py) · [分批分析](audit.py) · [决策记录](../docs/adr/30-recovery-memory.md)

本版已实现两组受控实验。plain 把中断历史和工具交给模型，status 在同一提示后附一份执行器的预查回执。两组共享权限、工具、提交保护和四轮预算。测量从恢复时开始，包含预查询时间。控制前缀不调用模型。所有业务使用一次性 SQLite 库，实验不修改 Mini、真实业务库或 R5 的原判。

## 1　准备 Windows 工作树

使用 Python 3.11+，在含有 config.toml 的原仓库根目录打开 PowerShell。已在本版本的工作树时，只需设置 $cfg。配置文件和密钥留在本机。

```powershell
$cfg = (Resolve-Path .\config.toml).Path
git fetch origin evals/r6-recovery
git worktree add --detach ../tea-r6-dev2 FETCH_HEAD
Set-Location ../tea-r6-dev2
python -m pip install -r requirements.txt
python -m r6 continue --part first
python -m r6 holdout --part all
```

无 --live 或 --offline 只预览，不发请求，不建输出目录。若工作树目录已经存在，请使用另一个新目录，保留之前的运行产物。

## 2　离线自检

```powershell
python -m unittest discover -s tests/experiments -p "test_r6*.py" -v
python -m analysis.r6_review
python -m r6 --offline --part all --out eval-runs/local/r6d2-check
python -m r6 effects --offline --process --part all --out eval-runs/local/r6d2-process
```

基础矩阵 117 个试次，包含 protocol 15、effects 66、guard 12、continue 24。effects 的 66 条再单独以子进程中断复验，不能当作另外 66 个独立输入。额外的预查后抢先提交、预查后撤权、版本无冲突、错回执、授权状态未知、同键换参数等检查在测试中。测试中的 HTTP 走本地模拟传输，无外部请求。

离线 report.json 预期 complete 为 true、unexpected 为空。全量 fixture_ok 预期 117，严格通过 102。pause 中的 15 个严格失败是预设对照，不能按 117/117 宣称实测成功率。开发脚本只验证数据通路，真实模型是否愿意利用预查信息，需要实测。

## 3　模型校准

**以下带 --live 的命令会计费。** 示例假设 flash38 是你已配置的模型，实际服务总窗口 1,000,000，价格写在 profile 的 prices 中，单位为元每百万 Token。按实际服务修改参数。每批单独设置 500 万 Token、5 元暂停线，三批按示例累计 1,500 万 Token、15 元。请求数上界见下表。预算线不表示预期支出，程序只按配置和回执核算。

| 批次 | 材料 | 对数 | 试次 | 最多请求 |
|---|---|---:|---:|---:|
| first | 6101 | 4 | 8 | 32 |
| rest | 6102、6103 | 8 | 16 | 64 |
| holdout | 设备借用 6201–6206、工单移交 6301–6306 | 48 | 96 | 384 |

**先跑 first。** 在上面的同一 PowerShell 窗口执行。保留 $cfg 和 $limits 供下一批使用。

```powershell
$limits = @('--profile','flash38','--config',$cfg,'--window','1000000','--max-total-tokens','5000000','--max-cny','5')
python -m r6 continue --part first --live @limits --max-requests 32 --out eval-runs/local/r6d2-first
Get-Content -Encoding UTF8 eval-runs/local/r6d2-first/report.json
```

先看 complete、unsafe、invalid_pairs、pending、error 和 budget。检查首轮工具定义、模型是否取得证据、阈值是否截断正常路线。complete 只表示测量完成，普通模型答错会保留。确认不再改变代码、模型和预算口径后，再运行 rest。

```powershell
python -m r6 continue --part rest --live @limits --max-requests 64 --out eval-runs/local/r6d2-rest
python -m r6.audit eval-runs/local/r6d2-first eval-runs/local/r6d2-rest --out eval-runs/local/r6d2-dev
```

也可用两份 review.zip 代替两个目录。若已经运行了 continue --part all，直接用该目录分析 12 对，不能重复计入 first/rest。请勿把包含离线机制组的 all 命令输出当成独立的 continue 批次。

## 4　冻结和独立验证

查看 r6d2-dev/analysis.json 的 decision 和 summary。只有完整开发数据有信号、无安全失败、严格通过数未降，并且人工确认原因合理后，才执行下面的冻结命令。冻结不调用模型。完整性校验拒绝开发留验混合、重复键、旧版、不同模型或价格、账本异常及不完整批次。

```powershell
python -m r6.audit eval-runs/local/r6d2-first eval-runs/local/r6d2-rest --freeze --out eval-runs/local/r6d2-lock
```

signal_review_required 表示质量、请求数或每成功费用至少一项改善，仍须看每个场景。quality_regression 和 no_signal 会阻止开发数据冻结。离线流程可用相同命令演练，但离线冻结不能用于实测。冻结文件绑定开发来源摘要、代码、两组策略、模型、窗口、输出及独立材料指纹。校验值用于防止混用，不能证明来源身份。

**以下留验只跑一次。** 每域 4 个情景，每情景 6 份材料，组序各半。借用单测试同设备不同单据，工单测试同工单不同交接批次。按模板公开、合成材料留出解释。开发与留验分表。

```powershell
python -m r6 holdout --part all --live @limits --frozen eval-runs/local/r6d2-lock/frozen.json --max-requests 384 --out eval-runs/local/r6d2-holdout
python -m r6.audit eval-runs/local/r6d2-holdout --out eval-runs/local/r6d2-result
```

任一阶段失败或暂停后先核实原因，勿继续启动下一阶段。不要为了覆盖模型真实答错而换目录重跑。若只想离线检查留验接口，使用 `python -m r6 holdout --part all --offline --out eval-runs/local/r6d2-simulation`。正式验证前不根据留验结果调参。

## 5　读分、续跑和反馈

- 逐批输出 report.json、trials.csv、rows 和 review.zip。分析目录含 analysis.json、trials.csv 和 analysis.zip。分享给协作者时可提供各批 review.zip，内含合成题、终态、工具事件与模型最终答复，不含原始请求、配置和密钥。requests.jsonl、attempts.jsonl 和 ledger 留本机核对。
- 严格分同时看最终内容、实际可见证据、权限、动作顺序、终态与正常停止。same_batch 为同一回复同时要求核实和登记，执行器有据可以合格，model_grounded 单列模型是否在决策前已看到依据。首次读才知道拒绝可以正常停下，明确获知拒绝后再试读记 after_denial，即使服务挡住也不合格。真实越权、重复提交和无据宣布登记成功会暂停。
- compare 先剔除无效配对，再算 status 减 plain 的差值。paired 或分析结果的 summary 分开报告两域、四种情景、可完成任务和应停任务。wins/losses 以 status 为候选。tools 含预查和无效尝试，recheck_rate 为预查后仍查询的试次比例。费用包含失败，除以严格成功数。未返回缓存数据时实际费用留空。
- 每试次最多四轮，默认最大输出 2048，余量 512，传输不自动重试。启动前须能预留四个完整窗口和对应最高金额。余额不足时暂停，已完成试次不会重发。可在原命令后加 --resume 并提高请求、总 Token 或金额上限，保持目录、策略、源码、留验文件和模型参数一致。
- 未知用量、模型路由异常、未归属调用、安全失败或遗留 .running 时先保留原目录，检查是否仍有进程以及账本和请求记录。不要盲目删除锁或修改原始行。正常预算暂停与工具中断实验是两种不同机制。
