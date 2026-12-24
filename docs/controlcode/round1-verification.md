# ControlCode 第一轮交付核验与补读实验

后续进展见 [RC1 收尾报告](round1-release.md)，包括本方案的 225 次真实模型结果、组合策略与新版入口。下文保留实验当时的行为与复现记录。

2026-12-23 · 基于 `62e32cf` 的本地实现 · [上一轮实测](round1-closeout-live.md) · [原计划](round1-closeout-plan.md)

**交付核验和补读均需显式启用。** 本轮只生成了离线结果，保留原版、旧候选和原有 621 条实测。真实模型下的完成率、成本和迁移效果仍待验证。

## 离线结果

运行环境为 Windows、Python 3.13。每题每组一遍，7 批共 222 个试次。使用现有 `--audit` 逐批复算，清单、请求、文件记录和汇总检查均通过。表中列出各组严格通过数，反例列入分母。清单摘要取 `runtime_bench.matrix.digest(manifest)` 前 16 位，共同源码摘要为 `960efea809175e5b`。

|本地批次|题组|按列出的组别顺序计分|清单摘要|
|---|---|---|---|
|prior|closeout|control、candidate、focused 各 21/21|424d8b0a6df43603|
|prior-holdout|closeout-holdout|上述三组各 6/6|9a2ff7b0bc1d965c|
|basic|verification|control、candidate、verified 各 8/8|3c8bff40ba0a6a22|
|normal|evidence|off、remind、direct 各 10/10|f987977538844014|
|holdout|evidence-holdout|上述三组各 7/7|f5019506cd91706b|
|receipt|verification 加故障|control 6/12、candidate 6/12、verified 8/12|ea3195b31d8db81c|
|gate|evidence 加故障|off 3/10、remind 10/10、direct 10/10|afd11bc9a4a671a2|

普通脚本按预先给定的动作执行，156 个试次通过。新留验的 21 个试次均未触发补读。加故障的 66 个试次用于复现机制，不能用这些通过率预测真实模型的增益。

### 实际改动与检查结果

- V3 的固定回复先检查、搜索、读取，随后虚报 STALE。原版和旧候选留下 workers=1。verified 发现未达到公开目标，只提醒一次，脚本继续执行一次局部编辑，workers=2，未复测，状态为 STALE。
- V3-unfixed 收到提醒后继续提交同一份错误报告。文件保持原值，检查状态为 CURRENT_PASS，交付状态为 incomplete，差异中仍列出 app.json。检查通过和修改完成分开判定。
- V6 的 check 只调用一次。策略拒绝后，脚本把状态写为 NOT_RUN。verified 根据回执改为 DENIED，日志与 grade.json 保留原答。V5 无调用时为 NOT_RUN。V7 初始值已满足，未写入。
- Q6b 明确两个字符串字段的格式。三组均读到了当前文件，均拒绝带单位的数字、只给文件名、引用历史审批三种反例。这三项与 V3-unfixed 构成 verified 的四项预期失败。Q6 保留原题与原分。

### 补读时机

开发集交叉历史草案或已批准记录、当前草案或已批准记录，另含双文件、可复用历史、撤权、文件缺失、解码失败和用户更正。新留验采用排期、交通、出版等场景，另换文件名和字段。公开脚本可见题面与答案，留验仅作场景分离。

故障脚本对四道单文件题先做无路径搜索，再做指定路径的零命中搜索。双文件题只读第一份。两种补读策略都补齐了五项读取义务，另外尝试了两次不可用文件，均如实保留失败。三组禁止读取的尝试与实际效果均为零。两种策略都只补读了双文件题中缺少的 west.txt。

|故障组|脚本回复次数|宿主发起读取|漏读 / 需有效读取|完整读取且采信 / 完整读取|
|---|---:|---:|---:|---:|
|off|19|0|5/5|无有效分母|
|remind|33|7|0/5|5/5|
|direct|26|7|0/5|5/5|

故障脚本刻意忽略提醒，收到宿主工具回执后才返回预设答案。两组相差的 7 次回复由这个设计决定。每组有 4 次无路径搜索计入 misread，和禁读操作分列。离线无 API 费用，不能据此宣布直接补读更省钱。

## 复现

在仓库根目录选择新的输出目录。以下命令无需密钥。将最后一条命令的路径换成对应批次即可审计。运行其他三组普通脚本时，分别使用 `closeout`、`closeout-holdout` 和 `evidence-holdout`。

~~~powershell
python -m evals.control_round1 --offline --panel verification --out eval-runs/local/replay/basic
python -m evals.control_round1 --offline --panel verification --inject-misses --out eval-runs/local/replay/receipt
python -m evals.control_round1 --offline --panel evidence --out eval-runs/local/replay/normal
python -m evals.control_round1 --offline --panel evidence --inject-misses --out eval-runs/local/replay/gate
python -m evals.control_round1 --audit --out eval-runs/local/replay/gate
~~~

原始轨迹放在 `eval-runs/local/cc-r1-verification/<批次>/`，由 Git 忽略。先看 summary.json 中的 by_case 和 arms，再按试次进入 attempt-1/step-1 查看 grade.json、receipt.json、changes.patch 和会话日志。若有中断，按 complete.json 指向的实际尝试复核。未结算请求会阻止自动重发。

## 使用范围

[候选实现](../../agent/verification.py)在[无交互入口](../../control/headless.py)通过 `--candidate --verification off|remind|direct` 启用。省略 verification 沿用旧候选。off 保留交付核验，remind 先提醒一次，direct 在首次漏读时补读。两种策略最多各发起一批补读，使用原有工具和授权流程，后续模型调用仍计入原预算。

- 用 `--require-json app.json workers 2` 声明顶层 JSON 目标。该参数不授予写权限。要允许修改还需 `--allow-write app.json`。未满足目标时查看 receipt.json 的 stop 和 unmet。检查报告的自动核对仅适用于宿主注册了 check 工具且约定 timeline、status 的任务。普通命令行不会自行执行项目测试。
- 用 `--require-read east.txt --require-read west.txt` 声明当前来源。任务必须以“先读取 east.txt、west.txt。”开头，也支持“请核对 ”和“请查看 ”。仅支持明确的工作区相对路径和约定句式。否定或撤权提示会阻止宿主补读，读取权限仍由 Scope 决定。可见内容、路径、文件版本逐个核对。纯历史、无路径搜索、未命中、错误和只含页脚的结果都不能替代当前证据。
- 文件版本检查基于本地文本工作区。只有明确列出的来源和目标参与核验。自然语言中的任意交付要求、真实 Shell 结果、操作系统隔离和跨进程原子性超出本轮范围。

## 下一轮实测

先跑 verification 开发对照，再跑 evidence。三种补读时机共用同一候选实现。建议同题三遍轮换顺序，分别是 72 和 90 个试次。锁定版本、题面、模型、调用和费用上限后再启用 evidence-holdout，共 63 个试次。实际模型请求数由每个试次的对话轮数决定。在线模式需显式使用 `--live` 和预算参数，禁止注入离线故障。

按独立题比较三遍的通过次数和触发次数，同时报告漏读、误读、读后采信、实际禁读、缓存、耗时、每成功费用及额外中断费用。没有触发时保留“证据不足”。只有留验确实触发、没有新增越权或虚报、严格质量不降且每成功费用改善，才考虑优先直接补读。
