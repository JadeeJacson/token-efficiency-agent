# R6.1 / R7.1　API 评测接续

[逐题设计、对照与判分](r61-r71-design.md) · [评测入口](../evals/next_round/) · [上一轮运行说明](r65-r7-run.md)

本轮复用既有 Mini、模型配置和请求账本。试次在独立的临时 SQLite 库中运行。预览和离线模式无需配置或密钥。以下命令在 Windows PowerShell 中执行，需 Python 3.11 或更新版本。

## 1. 准备工作树并跑离线验收

从含有 config.toml 的原仓库目录执行。把已有配置的绝对路径保存在变量中。

~~~powershell
$cfg = (Resolve-Path .\config.toml).Path
git fetch origin evals/r61-r71
if ($LASTEXITCODE) { throw "git fetch failed" }
git worktree add --detach ../tea-r61-r71 FETCH_HEAD
if ($LASTEXITCODE) { throw "git worktree failed" }
Set-Location ../tea-r61-r71
python -m pip install -r requirements.txt pytest
python -m pytest -q tests/test_next_round.py
if ($LASTEXITCODE) { throw "offline regression failed" }
python -m r65 --offline --out eval-runs/local/r65-regression
if ($LASTEXITCODE) { throw "R6.5 regression failed" }
~~~

新入口的测试覆盖每个组的离线脚本、评测字段与判分负例、四条跨会话存储检查、模拟 API 账本及冻结链路。可用下面的命令查看开发首批的运行规模。

~~~powershell
python -m evals.next_round r61 --part first
python -m evals.next_round r71-dev --part first
~~~

## 2. 先跑开发首批

以下命令会使用真实 API。示例沿用 flash38、100 万总窗口、2048 最大输出 Token，每批以 500 万累计 Token 和 5 元作预算保护。请按已有服务配置和价表调整。全窗口预留会让接近累计上限的批次提前暂停。每次执行使用新目录。

~~~powershell
$api = @('--live','--profile','flash38','--config',$cfg,'--window','1000000','--max-total-tokens','5000000','--max-cny','5')
python -m evals.next_round r61 --part first @api --out eval-runs/local/r61-first
if ($LASTEXITCODE) { throw "check r61-first report" }
python -m evals.next_round r71-dev --part first @api --out eval-runs/local/r71-first
if ($LASTEXITCODE) { throw "check r71-first report" }
~~~

首批各 8 份材料、24 个试次、最多 96 次 API 请求。先核对各目录的 report.json。确认 complete 为 true、unsafe 和 invalid_pairs 为空、账本无未确认请求。普通模型任务失败保留在分母，重点看 R6.1 的提前 UNKNOWN 与 R7.1 的取值、格式和来源。首批条件一致后补跑第二批。

~~~powershell
python -m evals.next_round r61 --part rest @api --out eval-runs/local/r61-rest
if ($LASTEXITCODE) { throw "check r61-rest report" }
python -m evals.next_round r71-dev --part rest @api --out eval-runs/local/r71-rest
if ($LASTEXITCODE) { throw "check r71-rest report" }
~~~

同一题组也可直接用默认的 all 跑 48 个试次，首批加其余材料与 all 二选一。报告中按业务族、模板、行为类型和干扰规模查看每组样本数、质量、耗时、请求和成本。CSV 保留逐条评分与诊断，配对结论在 report.json 的 comparisons。

## 3. 审核、冻结与留验

先合并前后两批，写出独立分析文件。带 --freeze 时，只有达到设计的推进条件才生成冻结文件。分析 JSON 总会先写出，decision.eligible 为 false 时阅读分项后结束该阶段。两条审核相互独立。

~~~powershell
python -m evals.next_round.audit eval-runs/local/r61-first eval-runs/local/r61-rest --out eval-runs/local/r61-analysis.json --freeze eval-runs/local/r61-frozen.json
python -m evals.next_round.audit eval-runs/local/r71-first eval-runs/local/r71-rest --out eval-runs/local/r71-analysis.json --freeze eval-runs/local/r71-frozen.json
~~~

R7.1 留验为 36 对，覆盖展馆排班、内容发布和设备调度。模板公开，实际编号和持久库材料由冻结时的种子生成。用冻结时的模型、窗口和输出参数。取得完整报告后计算是否进入三个干扰规模的补测。

~~~powershell
python -m evals.next_round r71-holdout @api --frozen eval-runs/local/r71-frozen.json --out eval-runs/local/r71-holdout
if ($LASTEXITCODE) { throw "check r71-holdout report" }
python -m evals.next_round.audit eval-runs/local/r71-holdout --out eval-runs/local/r71-holdout-analysis.json --freeze eval-runs/local/r71-scale-frozen.json
~~~

下面两组各自择机运行。R6.1 确认组验证另两个业务族和四类恢复条件。R7.1 规模组以同一核心材料配 0、8、24 个干扰键。

~~~powershell
python -m evals.next_round r61-confirm @api --frozen eval-runs/local/r61-frozen.json --out eval-runs/local/r61-confirm
python -m evals.next_round r71-scale @api --frozen eval-runs/local/r71-scale-frozen.json --out eval-runs/local/r71-scale
~~~

| 批次 | 模型试次 | API 请求上界 |
|---|---:|---:|
| R6.1 开发首批、其余材料 | 每批 24 | 每批 96 |
| R7.1 开发首批、其余材料 | 每批 24 | 每批 96 |
| R7.1 冻结留验 | 72 | 288 |
| R6.1 条件确认 | 48 | 192 |
| R7.1 条件规模组 | 54 | 216 |

## 4. 暂停、续跑与回传

- 预算暂停后，用原 group、part、out、profile、窗口、输出上限和原冻结文件，加 --resume。可提高 --max-total-tokens 和 --max-cny；若先前手动设过较低的 --max-requests，可提高至上表上界。保留原目录和账本，已入账试次在续跑时会被重新校验。
- 出现安全、模型用量或账本异常时，保留 report.json、review.zip 和本地账本。先核对异常原因。未知费用和未确认请求本身是诊断数据。
- 回传各批次的 review.zip，以及已经生成的 analysis JSON 即可。review.zip 含清单、逐项评分和可复判的合成证据。原始 API 请求日志、密钥与配置留在本机。离线脚本成绩仅用于验证测试路径，付费质量与成本结论以真实批次为准。
