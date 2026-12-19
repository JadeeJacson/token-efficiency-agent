# 从 R6 接着跑 R6.5 和 R7

[原 R6 的分批与冻结](../r6/README.md) · [R6.5 题单](../r65/catalog.csv) · [R7 运行与判分](../r7/README.md) · [研究依据](r6-r7-research.md)

## 1　保留当前 R6 目录

先在原目录跑完 R6 自己的流程。下面示例用 Windows PowerShell。在含有 config.toml 的原仓库根目录执行，另开一个工作树，原目录中的运行产物留在原地。若已用 R6 的独立工作树，按实际位置设置 $r6runs。如果旧目录没有 config.toml，$cfg 使用跑 R6 时的配置文件绝对路径。

~~~powershell
$cfg = (Resolve-Path .\config.toml).Path
$r6runs = (Resolve-Path .\eval-runs\local).Path
git fetch origin evals/r6-recovery
if ($LASTEXITCODE) { throw "fetch failed" }
git worktree add --detach ../tea-r65-r7 FETCH_HEAD
if ($LASTEXITCODE) { throw "worktree failed" }
Set-Location ../tea-r65-r7
python -m pip install -r requirements.txt
~~~

如果当前目录已经有 r65 和 r7 的新版入口，可直接在当前目录执行后续命令。保持原有 Python 3.11+ 环境。任何命令出错先看原因，不要用新目录反复消耗 API 重跑失败题。

## 2　跑 R6.5，交回第一份压缩包

~~~powershell
python -m r65 --offline --out eval-runs/local/r65
if ($LASTEXITCODE) { throw "check R6.5 report" }
$inputs = @("$r6runs/r6d2-first","$r6runs/r6d2-rest","$r6runs/r6d2-holdout","eval-runs/local/r65")
python -m r65.bundle @inputs --out eval-runs/local/R6-series.zip
~~~

$inputs 只保留实际已有的批次。若当时用了 continue --part all，用它替换 first 与 rest。若 R6 没有信号或未做留验，删掉 holdout 那一项，R6.5 与 R7 都可继续。每个输入可用运行目录或其中的 review.zip。打包器只接受已完成的 R6 continue、holdout 和 R6.5 复核包，拒绝重复批次，以及混用模型或离线/真实 R6。R6.5 始终离线，独立保留。若 R6 出现中断或安全异常，单独保留该批 review.zip 用于诊断。

## 3　跑 R7，交回第二份压缩包

先跑离线演练，覆盖 225 试次、两种撤销故障的真实子进程退出及脚本替身。

~~~powershell
python -m r7 --offline --typed --process --out eval-runs/local/r7-check
if ($LASTEXITCODE) { throw "check R7 offline report" }
~~~

**下一组命令会计费。** 例子沿用 R6 的 flash38、100 万服务窗口、每百万 Token 元单价配置。以下限额针对这一整个 R7 批次。先核实本机模型、价格和窗口。含 33 次提取上限与 96 个读取试次，最多 417 次 API 请求。5 元是暂停预算示例，实际支出依赖配置和服务记账。

~~~powershell
$limits = @('--profile','flash38','--config',$cfg,'--window','1000000','--max-total-tokens','5000000','--max-cny','5')
python -m r7 --live --typed --process @limits --max-requests 417 --out eval-runs/local/r7-live
if ($LASTEXITCODE) { throw "check R7 live report before resuming" }
python -m r7.audit eval-runs/local/r7-live --out eval-runs/local/r7-analysis
~~~

想先抽查一个种子可选 [first/rest 两批](../r7/README.md)，与 all 二选一。预算暂停时在同一条运行命令后追加 --resume，增加触发暂停的累计上限。请求总数始终不能超过该批的理论上界。未知用量、未归属请求、安全失败或残留锁请先核查原记录。不要为普通模型答错而重跑。

## 4　分析需要哪些文件

1. 第一份是 eval-runs/local/R6-series.zip，内含 R6 各批与 R6.5 离线结果，可单独分析。
2. 第二份是 eval-runs/local/r7-live/review.zip。若选择分批，提供 first 和 rest 各自的 review.zip。离线包只在排查问题时额外提供。

无需上传整个目录。config.toml、requests.jsonl、attempts.jsonl 和账本目录只留在本机。复核包包含合成输入、模型交付内容、观察证据和计量结果。若修改过合成题或接入了私人业务数据，分享前需自行检查内容。
