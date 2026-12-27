# R4.1 运行手册

[设计、题号与判据](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/docs/r4-design.md) · [156 行固定题单](catalog.csv) · [生成器](suite.py) · [策略](runtime.py) · [配对分析](audit.py)

在仓库根目录运行，Python 3.11+，沿用已有 requirements.txt 和本机配置。R4 放在独立入口以保留 R2/R3 续跑的实现指纹。它复用 scale 的 Agent、工具、工作区、判分、预检和持久化账本。没有改动 Mini 的默认行为。

## 先看题和做离线回放

```powershell
python -m evals.r4 boundary --part first
python -m evals.r4 boundary --part first --export --out eval-runs/local/r4-first-material
python -m evals.r4 boundary --part first --offline --out eval-runs/local/r4-first-check
python -m evals.r4 scan
python -m unittest discover -s tests/experiments -p test_r4.py -v
```

不加模式只预览。导出的 tasks.json 含完整题面、文件、历史、标准答案与证据。manifest.json 保存每次的题号、策略、种子、轮次、顺序与模型配置摘要。每次新运行使用未创建的输出目录。离线脚本仅读可见消息和工具定义，状态 replayed 不计入模型通过率。

## 第一阶段实测

以下命令会调用付费接口。示例与上轮相同，假定服务端真实总窗口为 1,000,000；如模型或服务有变化，按实际上限填写。flash38 的模型、思考档和单价取自本机配置。先检查 90 次校准结果，再跑余下 180 次。两者用相同代码、配置和顺序种子。

```powershell
python -m evals.r4 boundary --part first --live --profile flash38 --window 1000000 --out eval-runs/local/r4-first
python -m evals.r4 boundary --part rest --live --profile flash38 --window 1000000 --out eval-runs/local/r4-rest
python -m evals.r4.audit eval-runs/local/r4-first eval-runs/local/r4-rest --out eval-runs/local/r4-boundary-analysis
```

first 只跑种子 2，rest 只跑 3、4。若选择一次跑完 270 次，去掉 --part 并改用新目录。不要再把整批与分批合并。首批出现测量异常、未授权实际改动、模型切换或题面错误时应先复核。校准后若改变规则，另开新版本。第一阶段正常费用按 R3 粗估 ¥1.55，实际随模型及重复结果变化。

## 各组独立运行

每组的请求预算略高于理论上界。表中金额是账本的硬上限，含预占，不能当作预计费用。每个输出目录独立计费，不会自动串行启动其他组。

| 命令中的组名 | 输入条件 | 试次 | 主请求轮次上限 | 理论请求上界 | 请求预算 | Token 预算 | 金额上限 |
|---|---:|---:|---|---:|---:|---:|---:|
| boundary --part first | 10 | 90 | 10 | 900 | 950 | 400 万 | ¥4 |
| boundary --part rest | 20 | 180 | 10 | 1,800 | 1,850 | 500 万 | ¥5 |
| boundary 全部 | 30 | 270 | 10 | 2,700 | 2,800 | 700 万 | ¥7 |
| orders | 24 | 216 | 10 | 2,160 | 2,250 | 700 万 | ¥7 |
| state | 12 | 144 | 10 | 1,566 | 1,650 | 2,000 万 | ¥20 |
| cache | 6 | 54 | 10 加 3 或 16 个收据 | 1,161 | 1,350 | 2,800 万 | ¥28 |
| repo | 24 | 96 | 8、12 对照 | 960 | 1,100 | 1,800 万 | ¥18 |
| joint | 12 | 96 | 12 | 1,296 | 1,350 | 1,600 万 | ¥16 |
| holdout | 48 | 144 | 10 | 1,440 | 1,500 | 600 万 | ¥6 |

第二阶段每组按下列形式独立执行，例如 orders。可把 orders 换为 state、cache、repo 或 joint，输出目录也换成对应名称。scan 只做 50 点离线推演。

```powershell
python -m evals.r4 orders --offline --out eval-runs/local/r4-orders-check
python -m evals.r4 orders --live --profile flash38 --window 1000000 --out eval-runs/local/r4-orders
python -m evals.r4.audit eval-runs/local/r4-orders/review.zip --out eval-runs/local/r4-orders-analysis
```

第三阶段使用已冻结的 [r4-frozen.json](r4-frozen.json)。按 mixed-proxy-v1 计数，不超过 3584 时交付全文，超过时日志用 indexed，源码用 preview。3584 是开发集 3K 与 4K 档之间的候选分界。留验只覆盖 2K 与 8K，无法确定最优分界。实测须显式传入配置，内容写入 manifest 并参与续跑核对。[policy.example.json](policy.example.json) 仅用于演示格式。

```powershell
python -m evals.r4 holdout --policy evals/r4/r4-frozen.json --offline --out eval-runs/local/r4-holdout-check
python -m evals.r4 holdout --policy evals/r4/r4-frozen.json --live --profile flash38 --window 1000000 --out eval-runs/local/r4-holdout
python -m evals.r4.audit eval-runs/local/r4-holdout --out eval-runs/local/r4-holdout-analysis
```

## 如何处理上限

- R3 的 8 次 max_turns 都出在 Repo。R4 普通任务由 8 轮调到 10 轮，Joint 调到 12 轮。Repo 在相同材料、相同策略顺序上同时测 8 和 12 轮。报表分开记录 turn_cap 和 main_turns。
- R3 的 6 次 window_preflight 属于本地保守字节预检。它们来自 512K 历史和 1000 KiB 全文编辑，R4 主计划没有重复这两档。仍保留窗口预检和 2,048 预留。peak_reservation 为本地估计峰值，包含输出额度及余量，不能当作真实 Token。请勿用虚报窗口解决拦截。
- 留存的 R2 两批与 R3 三批都没有预算暂停记录。R2 最高单次输出 4,150，R3 为 3,397。默认 --max-tokens 维持 8192。若服务明确支持且看到 length，下一批可单独调整。输出上限越大，预检查和计费预占越高。
- 单试次 --job-tokens 和 --job-cny 从上轮常用 300 万和 ¥3 提至 400 万和 ¥4。每请求先按整个真实窗口预占，再按确认用量、最高输入价和实际输出结算。缓存折扣只体现在结果费用。若剩余额度不足以预占下一次请求，会提前暂停。
- 若预算暂停，在原命令加 --resume，并给出提高后的累计值，如 --max-total-tokens 8000000 --max-cny 8。还可单独覆盖 --max-requests、--job-tokens、--job-cny。已落盘记录跳过；中途试次重头运行，旧费用保留，相关试次不计有效配对。不能通过续跑更换窗口、输出上限、实现、模型、路由或题集。若进程被强制终止，先确认没有其他进程使用该目录，再处理遗留的 .running。
- 默认连续两条服务异常时停止，返回模型或用量不一致时保留预占。退出码 2 需查看 report.json 的 pending、invalid、limits_hit、budget、all_measured 和 excluded_pairs。预算未耗尽不保证模型成功。

## 分析与分享

每组输出 report.json、trials.csv 和 review.zip。复盘可分享 review.zip；本地另有完整请求、回答、轨迹、清单、环境和账本，公开前另行检查。r4.audit 只读已完成的 R4 实测目录或 review.zip，拒绝脚本得分、重复键、不同配置和跨组混合。输入不同组时分别运行。

- summary.md 按 case 给出新增通过、丢失通过、每成功成本、典型耗时、种子胜出比例及基线波动。每成功成本计入可判分失败。耗时为双方成功的逐对相对变化中位数。
- trials.csv 提供分项判分、停止原因、预检占用、路由动作、阶段和顺序。具体 checks、缓存命中、摘要开销及工具轨迹见原始逐行记录。
- analysis.json 提供对照明细、双过 Token 和请求数变化、按种子重抽的区间及异常清单。每格至少 10 个种子才展示区间。Repo 比较同臂不同轮数，Joint 比较同臂不同题面。组合交互另看原报告 interactions 中 all_pass 为真的记录。
- 首轮开发每个组合只有 3 个不同材料种子。70% 的胜出比例在 3 个完整可比输入时实际要求 3/3。缺少可比输入时直接看原始计数，不能把某题三次重复当作三道独立题目。
