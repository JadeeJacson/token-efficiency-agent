# R5B · 交付检查与证据提醒

[逐题设计与判分](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/docs/r5b-design.md) · [138 条配置和完整题面](catalog.csv) · [执行适配器](runtime.py) · [ADR 29](../../docs/adr/29-delivery-hooks.md)

从仓库根目录运行，沿用 R5A 的 Python 3.11+ 和 requirements.txt。只操作内存文件。读取沿用 R4 冻结路由，工具定义固定为 R5A 的 read、write、search_result、fetch。R5A 尚未选出的配置不影响本轮。不要在正在运行 R5A 的工作区切换分支。可在现有仓库另开工作树。

```powershell
git fetch origin evals/r5b-hooks
git worktree add --detach ../tea-r5b origin/evals/r5b-hooks
Set-Location ../tea-r5b
python -m evals.r5b stop
python -m unittest discover -s tests/experiments -p "test_r5b.py" -v
python -m evals.r5b stop --offline --out eval-runs/local/b-stop-demo
python -m evals.r5b.replay eval-runs/local/b-stop-demo --out eval-runs/local/b-decisions
```

预览无请求、不建目录。首批有 10 个输入、50 次试次。先在 trials.csv 对照 stop-simple-1101 的 off、observe 和 schema。离线脚本先口头作答，observe 记录漏写，schema 才发提醒，随后脚本写文件、回复完成。再看 shape 和 decoy 如何区分格式错与值错。decisions.json 在**相同首次结束状态**上算出五种策略是否会提醒，不推断模型收到提醒后会怎样回答。

## 运行顺序

| 阶段 | 问题 | 输入配置 | first / rest / all 试次 | all 请求上界 |
|---|---|---:|---:|---:|
| stop | 漏写、结构错误及误提醒 | 30 | 50 / 100 / 150 | 1500 |
| evidence | 何时提示补读 | 18 | 18 / 36 / 54 | 540 |
| timing | 同一句放在哪里 | 12 | 16 / 32 / 48 | 480 |
| extract | 交付方式由谁提取 | 24 | 40 / 80 / 120 | 1272 |
| joint | 证据与停止检查的四种组合 | 18 | 24 / 48 / 72 | 720 |
| holdout | 新种子和新文件名，确认冻结方案 | 36 | 12 / 60 / 72 | 720 至 756 |

默认一次重复。每条试次最多 10 次主请求，共享给撤销前的确认、初次交付和补救。main、aux 和 hybrid 至多另加一次提取请求。每个输出目录独立记账，换新目录运行。以下全程离线，含预期失败。只看 fixture_ok 是否符合预期，passed 为空。导出的 tasks.json 有答案，留在本地。

```powershell
foreach ($stage in 'stop','evidence','timing','extract','joint','holdout') {
    python -m evals.r5b $stage --part all --offline --out "eval-runs/local/b-check-$stage"
    if ($LASTEXITCODE -ne 0) { break }
}
python -m evals.r5b stop --part all --export --out eval-runs/local/b-material
```

## 真实请求前

只在 R5A 核账后选择模型、档位与预算。建议先校准 stop first。以下示例会计费，窗口、价格和上限须按实际服务核对。新工作树不含 config.toml，可通过 --config 指向原配置。示例假设已在当前目录配置 flash38，单价按每百万 Token 人民币填写 input、cached、output。所有上限均为每次运行的保护阈值，不能用来估计实际费用。

```powershell
$limits = @('--window','1000000','--max-requests','500','--max-total-tokens','6000000','--max-cny','6')
python -m evals.r5b stop --part first --live --profile flash38 @limits --out eval-runs/local/b-stop-first
```

打开 report.json，先查 pending、invalid、missing_cost、budget.unknown、budget.interrupted_jobs，再看 Stop 的 need、detected 和 reminded。优先检查误写、误拦、停止原因与首次失败，保留正常失败行。没有触发时保留基线，不用离线补救比例代替实测。

```powershell
$rest = @('--window','1000000','--max-requests','1000','--max-total-tokens','12000000','--max-cny','12')
python -m evals.r5b stop --part rest --live --profile flash38 @rest --out eval-runs/local/b-stop-rest
python -m evals.r5b.audit eval-runs/local/b-stop-first eval-runs/local/b-stop-rest --out eval-runs/local/b-stop-analysis
```

evidence、timing、joint 分别替换阶段名和输出目录，先预览再设上限。extract 另传 --aux-profile 指定独立配置。主模型与辅助模型共用较小的可用窗口和同一本账，按两者最高输入价和最高输出价预留，实际费用逐请求结算。可以让同模型走两个角色验证管线，但无法据此说明小模型的效果。

- 默认输出上限 8192，预留 2048，单题 500 万 Token、5 元，工具动作最多 80 次。整批四个上限都必须明确给出。连续两个运行异常暂停，预算、模型或用量异常按账本状态处理。缺少缓存明细时费用留空。
- 续跑使用同一目录、命令和 --resume。已写行保留，未完成试次从头启动，已尝试费用仍计入账本。硬退出后先备份并核对 .running、ledger 和 attempts.jsonl。中断试次单列，不能混入配对结论。
- 保留 manifest.json、tasks.json、rows、trials.csv、report.json。review.zip 只含清单、逐项表、汇总和行记录。含环境摘要、行为和指纹，分享前审查。原始请求及会话只留本机。audit 仅接收无重复、同配置、完整实测的目录或 review.zip。不同版本用各自代码复核。
- 留验前将 [示例](policy.example.json) 另存并根据开发结果选择 source、stop、evidence，记录理由和 Get-FileHash 的结果。先运行 python -m evals.r5b holdout --part all --policy 路径 预览，再配齐 --live 和预算参数。实测只接受 all，首次看分后如要调参，应更换材料。示例没有实测优胜含义。
