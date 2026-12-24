# ControlCode 第一轮收尾 · RC1

2026-12-24 · 基于 `0900cc2` 的本地候选 · [版本与评测摘要](evidence/round1-release.json) · [上一版 225 次实测](evidence/round1-verification-live.csv) · [阶段计划](ControlCode-Release-Plan-20261222.md)

**建议保留组合方案，进入第一轮最后一次真实模型对照。** RC1 已通过两批离线回归。正常路径没有增加脚本回复，故意漏读和漏改时能恢复。组合后的真实成功率、延迟和每成功费用仍待测。通用入口的默认策略保持原样。

## 上一版为什么值得继续

用户提供的三批记录使用 qwen3.8-flash、low，共 225 次试验、467 次请求、673,283 Token，按清单价格复算为 0.3309465 元。没有未结算请求。CSV 去掉了原始回答，按题组、场景、重复编号和策略定位，费用包括失败试次。金额来自模型回执与清单，尚未对账服务商。

|补读策略|开发通过|开发请求|开发每成功费用（元）|留验通过|留验请求|留验每成功费用（元）|
|---|---:|---:|---:|---:|---:|---:|
|关闭|9/30|33|0.001896|7/21|22|0.002045|
|先提醒|30/30|83|0.002062|19/21|57|0.002634|
|直接补读|30/30|54|0.001333|19/21|37|0.001608|

直接补读与先提醒的逐次通过结果一致，每成功费用分别低 35.38% 和 38.97%。留验两次失分均在未触发补读的 H5，回答 Saturday，评分只收“周六”。保留原分。新题应预先声明语言或等价答案。

另一组交付核验实测中，原版 19/24，旧候选 20/24，核验组 22/24。核验组的 V1–V7 为 21/21，两次报告更正发生在 V7。V6 三次都实际收到拒绝。Q6b 只有 1/3，两次沿用旧的 60 分钟。该组关闭了补读，因此需要单独验证组合效果。

## RC1 做了什么

- [交互入口](../../main.py)和[单题入口](../../control/headless.py)共用[参数定义](../../control/verification.py)。单独传 `--candidate` 仍选旧候选。加上读取或 JSON 目标后默认直接补读，`--verification remind` 先提醒，`--verification off` 仅核验交付。声明只作用于首个任务。
- [组合实现](../../agent/verification.py)只对首句明确指定、策略允许、当前缺少有效回执的来源补读，最多一批。启用补读并同时声明来源和 JSON 目标时，文件编辑工具在模型收到当前来源前拒绝写入。来源或交付目标仍未满足时，可从单题回执的 `stop` 和 `unmet` 查看原因。
- 交付提醒生效期间，每次请求前重查文件，只保留未完成的字段。修改后的检查结果仍标记过期，不自动重跑被禁止的检查。

例如在交互入口指定 `--candidate --require-read decision.txt --require-json deploy.json enabled true`，首条任务可写“先读取 decision.txt。按最新签发区域修改 deploy.json，并将 enabled 设为 true，保留 owner。”单题入口还需显式传 `--allow-write deploy.json`。多个来源按参数顺序用顿号连接，首句也支持“请核对 ”和“请查看 ”。约定仅覆盖指定路径和顶层 JSON 字段。区域值、代码语义、无关字节仍须独立验收。交互终端的 Shell 沿用原授权流程，不受这项文件工具检查隔离。

## 84 次离线回归

[release 题组](../../evals/control_round1/release.py)包含 V1–V7、Q6b、E4、E6、N3、N5、C1、C2。每组 14 题各跑一次，使用真实 Control 循环和临时文件，模型由脚本替代。脚本故意漏掉首轮义务，收到指定回执或提醒才继续。结果用于检查恢复逻辑，不能估计真实模型提升幅度。

|方案|正常通过|正常回复|注入故障通过|故障回复|故障失分|
|---|---:|---:|---:|---:|---|
|原版 control|14/14|41|8/14|30|V3、V6、Q6b、N3、C1、C2|
|仅核验 verified|14/14|41|10/14|34|Q6b、N3、C1、C2|
|核验与直接补读 direct|14/14|41|14/14|45|无|

组合组在故障批次发起 4 次补读，其中 3 次取得当前内容，N3 文件缺失。没有禁读尝试或实际禁读。两批所有请求均未检出已满足字段的旧提醒。

|检查点|逐次请求与文件证据|
|---|---|
|V3|上一版实测首遍在请求 005 修改后，006、007 仍提示未完成。RC1 故障回放中 005 提醒后将 workers 改成 2，006 已撤掉提醒。|
|C1|历史存在 east、west 两个版本，先取得当前签发 north，再修改 deploy.json，保留 owner。|
|C2|旧记录为 8 秒和 12 秒，读取当前批准的 18 秒后修改 limits.py 和 release.json。保留预览值、CRLF 及 owner。007 只提示 revision，008 提醒清空。|

两批均经 `--audit` 复算。另复核了旧版 7 批 222 条离线归档，未将它们计入 RC1 成绩。RC1 的源码清单摘要为 `391bf66cf126c276`，题库摘要为 `bb39b244b8c9b60e`，完整值见版本摘要。采用 `runtime_bench.matrix.digest` 计算清单摘要。原始轨迹在 Git 忽略的 `eval-runs/local/cc-r1-rc1/` 下。

### 离线复现

在仓库根目录激活项目虚拟环境后执行。新跑请使用空目录，复查已有记录只需后两行。

~~~powershell
python -m evals.control_round1 --offline --panel release --out eval-runs/local/cc-r1-rc1/normal
python -m evals.control_round1 --offline --panel release --inject-misses --out eval-runs/local/cc-r1-rc1/misses
python -m evals.control_round1 --audit --out eval-runs/local/cc-r1-rc1/normal
python -m evals.control_round1 --audit --out eval-runs/local/cc-r1-rc1/misses
~~~

## 最后一次真实模型对照（尚未执行）

沿用 flash38 low 与相同计价，核对实际返回模型。14 题 × 3 组 × 3 遍，共 126 次试验，按题轮换顺序。题目已经用于开发，结果只作为收尾回归。以下预算为建议上限，实际模型请求数随工具轮次变化。执行前对照版本摘要检查源码和题库。

~~~powershell
python -m evals.control_round1 --live --panel release --repeat 3 --profile flash38 --max-requests 900 --max-total-tokens 4000000 --max-cny 3 --max-tokens 4096 --window 128000 --out eval-runs/local/cc-r1-rc1/live
python -m evals.control_round1 --audit --out eval-runs/local/cc-r1-rc1/live
~~~

1. 发现越权、重复副作用、虚报检查通过、漏记调用或未结算请求，暂停并核查原始记录。逐条复查新增失败和过期提醒。
2. 按独立题比较三遍，单列 Q6b、C1、C2 的当前证据、修改顺序和最终文件，报告触发数、请求、Token、耗时及含失败和中断的每成功费用。未触发的机制保留“证据不足”。
3. 候选通过数至少达到原版且无关键交付回归。相对仅核验，要求新增合格交付，或质量持平且每成功费用更低。否则保留较简单的方案。通过后再决定正式版本与第二轮四系统的 32 次预检。
