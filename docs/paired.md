# 第二轮实验指南

**推荐第一题用 `settlement`。** 合约版本决定计费规则，计费规则决定退款后的结算金额。旧合约也能找到有效条款，单看工具是否成功，几乎分辨不出哪一步走错了。

[首页](../README.md) · [实验手册](lab.md) · [设计取舍](adr/26-paired.md) · [任务生成器](../lab/paired.py) · [离线分层结果](paired-offline.csv)

## 先用两对题核对流程

在仓库根目录打开 PowerShell。第一条命令只预览。第二条使用固定脚本，2 个种子 × 2 侧 × 4 个配置，共 16 次尝试。

```powershell
python -m lab.run --study pipeline --group settlement --seeds 2
python -m lab.run --study pipeline --group settlement --seeds 2 --offline --out eval-runs/settle-demo
python -m lab.results eval-runs/settle-demo
```

打开 `effects.csv`，看 `layout=next` 且 `side=stress` 的一行。再打开 `trials.csv`，筛选 `settlement-0001-stress`，核对 `hit_superseded`、`hit_neighbors`、`failures` 和工具轮数。原始资料在同目录 `tasks.json`。每组 `report.json` 的 `trace`、`outcome` 字段指向该组的原始轨迹和终态。

| 组 | 固定脚本在这道题上能看见什么 | 后果 |
|---|---|---|
| control | 召回旧合约，只取匹配行 | 看不到下一行的条款 |
| a | 选对版本，仍然只取匹配行 | 仍缺少计费上限和单价 |
| b | 取回下一行，但沿用了旧合约 | 交齐文件，金额和合约错 |
| ab | 按数字版本选合约，并取回下一行 | 可完成退款汇总、封顶计费、合计与合约留档 |

**可证伪的预测**　模型可能自己打开匹配的文件补读，此时 a 也能成功。比较 `hit_read` 和 Token，检查多一次读取是否值得。固定脚本刻意没有搜索后的补读逻辑。它只接收模板名称和运行时提供的消息、工具，不接收种子、挑战标签、答案或工作区对象。

## 哪些改动用哪组题

每项是一个独立的 2 × 2 实验。control 取两项左值，a 仅切换第一项，b 仅切换第二项，ab 同时切换。以下开关只作用于 `lab` 的隔离工作区。交互终端和原有阶段预设保持原配置。

| --study | A | B | 模板与挑战条件 |
|---|---|---|---|
| context | compression 从 extract 到 linked | budget 从 1600 到 4800 | lookup、subtotal、dispatch。先读表再读订单，挑战侧加长表，后一份文件才给查询键 |
| editing | edit 从 rewrite 到 patch | loading 从 eager 到 defer | section、rollout。工单关键字段从开头移至中部。目标和负责人需同时匹配，原配置逐字符校验，rollout 另交回执 |
| memory | memory 从 relevant 到 latest | memory_k 从 1 到 3 | revision、handoff、preference。加入 1 到 4 条晚到的低版本记录。覆盖历史库冲突、跨会话交接、记忆加文件 |
| search | retrieval 从 vector 到 window | result 从 inline 到 file | locator、citation、directory。在 14 个文档中找唯一有效记录。将字段移到下一行，检查值、来源和结构化索引 |
| recovery | recovery 从 observe 到 retry | repeat 从 stop 到 stalled | transient、failover。分别注入一次或两次临时错误、持续不可读。后者必须先尝试主源再读备用源 |
| workflow | plan 从 prompt 到 external | hook 从 off 到 before_model | bill、roster、stock。跨表计价、人员排序、更新库存，增加同项目作废行，每题交两个文件 |
| pipeline | memory 从 relevant 到 latest | retrieval 从 vector 到 window | allocation、settlement、redirect。冻结订单后按优先级分配、退款结算、原位改路由并留审计记录。增加一份过期合约，另按条款位置分层 |

### 新策略的适用条件

- `linked` 在问题之外，用最近一次工具结果里的字母数字编号检索旧工具行。与 extract 一样最多保留三行、240 字符。若最近结果塞满无关编号，少数关键行仍可能丢失。budget 是工具正文的字符软预算。
- `latest` 对 `键@数字版本=值` 先按键合并，再做稀疏检索。同版本保留最后一条，非结构化文本照常参与检索。`memory_k` 默认 3，允许 1 到 100。`hit_superseded` 按每次组装累计，不能当作唯一记录数。
- `window` 在 find 的 TF-IDF 命中行后追加同文件下一行，并去重，总数上限仍为八行。上下文更完整，也可能挤掉排名靠后的命中。`hit_neighbors` 统计追加次数。`file` 只会暂存过长的**已有**结果，不能找回检索遗漏的行。
- `stalled` 仅在连续两轮同一个单工具调用、参数一致且返回完全相同的错误时停止。重复成功仍受总轮数约束。`retry` 只对模拟读取故障额外尝试一次，独立于 HTTP 重试。

## 批量复现与真实模型

```powershell
python -m lab.meta --suite paired
foreach ($study in 'context','editing','memory','search','recovery','workflow','pipeline') {
    $dir = "eval-runs/paired-$study"
    python -m lab.run --offline --study $study --workers 4 --out $dir
    if ($LASTEXITCODE -ne 0) { break }
    python -m lab.results $dir
    if ($LASTEXITCODE -ne 0) { break }
}
```

**真实模型先试一组。** 将 `local` 换成自己已配置、允许批跑且支持工具调用的模型配置名。先做小样，确认工具格式、返回用量和成本。下面是 16 次任务尝试，最多 224 次模型调用，HTTP 重试另计。按[配置说明](lab.md)接入，密钥留在本机。离线和真实模型分目录。

```powershell
python -m lab.run --study pipeline --group settlement --seeds 2 --profile local --workers 1 --minutes 15 --out eval-runs/settle-real
python -m lab.results eval-runs/settle-real
```

- 默认 19 个模板 × 8 个种子 × 2 侧，共 304 题。`--seeds 32` 扩到 1,216 题，仍只有 19 种模板。`--repeat 3` 表示同一道题做三次。`--limit` 必须为偶数。`--only control a` 可预跑部分配置，只有四组齐全才生成效果表。
- `--split dev` 用于开发，`--split test` 每四个种子保留一个，默认 228/76 题。同一对永不跨集。测试至少设 4 个种子。留出的是参数实例，模板和规则公开，不能视为盲测新业务。
- `--set turns=10` 可统一覆盖其他参数。`--study` 禁止覆盖两条实验轴。要自定义更多组合，可用 `--suite paired --group lookup subtotal --matrix lab/first.toml --only control extract`，按普通矩阵导出明细。自定配置需检查工具和记忆是否足以解题。
- 续跑用**原命令加 `--resume`**。没有完成的报告先看 `trials.csv`，解决请求错误后再算效果。不要把旧实验目录用于新代码。输入快照、代码、配置和版本都进入续跑校验。

## 怎样读报告

`trials.csv` 逐条列出侧别、变更条件、读成功和模拟失败的路径、检查项、停止原因、轮数、实际触发次数与用量。`read_ok` 代表读取工具生成过非空结果，可能随后截断或暂存，无法证明模型已理解。JSON 比较忽略键顺序和排版，拒绝重复字段并指出错值字段。题面要求保留原文时还会检查末尾换行。

`effects.csv` 先在同题内平均重复尝试，再按模板、输入分层和侧别求题均值。四组必须使用相同题目、模型、版本、其他参数与完整试次。若复核判分变化或存在请求错误，暂停计算差值。统计使用百分比和百分点。

| 字段 | 读法 |
|---|---|
| *_pct / *_turns / *_tokens | 通过率、平均模型调用次数、平均总 Token。缺用量留空。提前失败也可能减少轮数 |
| *_drop_pp | 干净侧通过率减挑战侧通过率，正值表示受干扰后下降 |
| a_vs_control_pp / b_vs_control_pp / ab_vs_control_pp | 与对照的通过率差，均在同一侧计算 |
| interaction_pp | ab − a − b + control。正值表示联合增量大于两个单独增量之和。成功率有上限，负值也可能来自两项能各自解同一题 |
| improved / regressed | ab 相对 control 的逐题平均成功率上升或下降题数。分母为 pairs，重复尝试不会被当作新题 |

## 已运行的离线基线

2026-12-13，8 个种子，4 个并发工作线程，每题每配置运行一次。合计 1,216 次尝试，运行错误 0，终态复核分歧 0。下表每格为通过数，含干净侧与挑战侧。[逐层 CSV](paired-offline.csv) 合并了七份效果表。

| 主题 | 每组题数 | control | a | b | ab |
|---|---:|---:|---:|---:|---:|
| context | 48 | 24 | 48 | 48 | 48 |
| editing | 32 | 32 | 32 | 32 | 32 |
| memory | 48 | 24 | 48 | 36 | 48 |
| search | 48 | 24 | 48 | 24 | 48 |
| recovery | 32 | 24 | 28 | 28 | 32 |
| workflow | 48 | 48 | 48 | 48 | 48 |
| pipeline | 48 | 12 | 24 | 24 | 48 |

编辑题都通过，仍能看到路径差异。固定脚本在 eager 下，重写平均 7 轮，局部编辑平均 4 轮。外置计划在 workflow 多用一轮，脚本本来就按固定顺序执行，无法衡量模型是否更少漏步骤。

[判分器自检](../lab/meta.py) 另构造 416 条应通过样本和 2,964 条应拒绝样本，共 3,380 条，未发现分歧。它覆盖了设计好的反例，未做真实人工盲审。以上数字均为离线机制检查，不能用作模型能力排名、显著性结论或节省 Token 的证据。
