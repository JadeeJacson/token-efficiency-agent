# 可提交的评测归档

[已有的命名批次](../README.md)可直接保存在 eval-runs 下。此目录提供可选的归档副本和校验清单，无需迁移历史数据。一次运行占一个新目录。日常输出放在已忽略的 `eval-runs/local/`。在仓库根目录使用 PowerShell 执行下面的命令，完全离线。

```powershell
python -m evals.run --offline --experiment first-read --tag smoke --out eval-runs/local/first-read
python -m evals.archive eval-runs/local/first-read --name 01-smoke-v1
python -m evals.archive eval-runs/archive/01-smoke-v1 --verify
Import-Csv eval-runs/archive/01-smoke-v1/index.csv | Format-Table id,status,execution_path
git status --short --untracked-files=all -- eval-runs/archive/01-smoke-v1
```

检查内容和版本后可以用 `git add -- eval-runs/archive/01-smoke-v1` 暂存。无需强制添加。归档程序不执行 Git 操作。

| 顺序 | 文件 | 怎么读 |
|---|---|---|
| 01 | manifest.json、tasks.json | 确定参数、来源和题目真值。旧批次有的只在 report.json 里记配置 |
| 02 | index.csv | 每个 trial 一行。按 arm、id、trial 筛选，raw、trace、outcome 都相对本批次根目录 |
| 03 | steps.csv | JSONL 的 L8 表示第 8 行。模型结果的 /calls/0 指向第 1 个调用。多轮模型可同时查看两类记录，耗时有重叠 |
| 04 | report.json、traces/*.jsonl、outcomes/*.json | 保留本次报告引用的实际日志和终态。模块实验按组再分一层目录 |
| 05 | results/*.json、agent/ | 模型研究的每个任务结果及多轮轨迹。保留运行器实际写出的字段 |
| 06 | trials.csv、effects.csv、decisions.csv、summary.json | 先用原实验入口生成所需派生表，归档时会一并带上 |
| 07 | sha256.json | 核对文件增删和字节变化，不能证明来源可信或科学结论有效 |

请传整批目录。只收录已落盘的结果，可保留失败样本和部分批次。检查 complete、status 和计划任务总数，再用于分析。相同名称禁止覆盖。归档排除配置文件、无关 JSON 和未引用的临时日志。常见凭据模式会被拦截，但无法自动识别所有私密数据。提交前检查题面、文件内容、模型回复、错误、内部地址和个人路径。发现敏感信息时保留本地原件，另做脱敏副本并注明处理方式。

## 阅读 v2 记录

先按 suite、dataset_version 和 grader_version 分组，单独查看 bridge。index.csv 和 lab.results 的 trials.csv 共享 family、layer、difficulty、axis_*、dimension_*、policy_*、role_* 与 cost 等列，缺失数据留空。cost 按保存时的计量和单价估算，单位为元。steps.csv 的 stage_index 对应原始日志中从 0 开始的阶段编号，同一阶段内可以定位 summary 和工具事件。重算旧题的结果放在 trials.csv 的 regraded 列，归档索引保留原判分。

## 跟一条已有记录走一遍

[patch-000 题面](../../evals/lessons/02_probes/01_patch.json) 要改独立一行，旁边有个容易误改的 mirror_active。打开[原始 JSONL](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/eval-runs/first-20261213-205948/patch/traces/2026-12-13_211116_596a0f714e.jsonl)，第 8 行读文件，第 14 行做局部替换，第 20 行重读，第 24 行结束。紧邻各事件的上一行有工具原文。随后对照[终态 JSON](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/eval-runs/first-20261213-205948/patch/outcomes/2026-12-13_211116_596a0f714e.json)和[组报告](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/eval-runs/first-20261213-205948/patch/report.json)。

这是历史批次的第 1 次尝试。4 次模型调用，3 次工具调用，5,660 ms，2,930 tokens，四项检查都通过。原报告版本带 +dirty，保留作案例，不归入 v0.3 成绩。
