# Selfset 早期校准与 TEA 缓存对照

依据已复核的 `tea-selfset-v2.1.2-cloud-handoff.zip` 和 `feat/controlcode-round2` 的 `0d9f7ec`。本页汇总已有结果。交接包内的 1,587 项文件与外层 SHA-256 清单一致。统计沿用交接包内的重判结果。

这是三题探索之前的历史记录。后续实测见[三题试跑](round2-pilot.md)和[Dev12 复盘](round2-stage-closeout.md)，不同环境的费用和成功率分开报告。

## 四系统校准

Selfset v2.1.2 Dev 题库共 42 题、207 轮。实跑选取同一排班业务、同一证据位置下的短消息、文件和连续长消息三条件。使用 qwen3.8-flash、low，四系统保留原生工具。每个条件每个系统各跑一次，每次 7 轮。

| 系统 | 全轮通过试次 | 轮次通过 | 请求 | 总 Token | 费用（元） |
|---|---:|---:|---:|---:|---:|
| TEA | 3/3 | 21/21 | 99 | 2,205,071 | 0.4846371 |
| Pi | 3/3 | 21/21 | 77 | 2,283,696 | 0.3949982 |
| DeepSeek Harness | 3/3 | 21/21 | 83 | 2,822,010 | 0.4891367 |
| MiniMax Code | 3/3 | 21/21 | 69 | 3,468,154 | 0.5307303 |
| 合计 | 12/12 | 84/84 | 328 | 10,778,931 | 1.8995023 |

TEA 总 Token 最少，费用高于 Pi。输入缓存与输出单价会改变总费用，因此分别记录各项用量。三条件只覆盖一个业务实例，且第六轮存在未用完整证据也可能答对的情况，无法区分长历史记忆能力或给出系统排名。

## TEA 缓存专项

独立沙箱数据与上面的容器校准分开统计。O 为原始策略，A 仅固定用户轮次标签，AB 在 A 上加入稳定历史回执等变化。五组包含 D-P01 正序和逆序两批，以及 D-P02、D-P04、D-P06 各一批。D-P01 重复出现，两次预算中断单独计账。

| 策略 | 全轮通过 | 五组费用（元） | 三组共同成功费用（元） | 含中断总支出（元） |
|---|---:|---:|---:|---:|
| O | 3/5 | 2.0392487 | 1.3311429 | 2.4660151 |
| A | 4/5 | 2.6478994 | 1.5300807 | 2.6478994 |
| AB | 4/5 | 1.9187858 | 1.2779137 | 2.4301140 |

- 五组配对包含失败、排除两次预算中断。AB 比 A 少花 27.54%，比 O 少花 5.91%。失败可能提前结束，不能直接用这一列估计同等质量下的节省。
- 只比较三组均全轮成功的批次，即 D-P01 逆序、D-P04 和 D-P06，AB 比 A 少花 16.48%，比 O 少花 4.00%。其中 D-P06 的 AB 比 A 贵。样本有限，保留候选预设，暂不把降幅写成通用优化成果。
- 共 15 条配对试次记录，另有 D-P04 的 AB 和 D-P06 的 O 两次预算中断。合计 506 次请求，支出 7.5440285 元，其中中断占 0.9380946 元。各组中断次数不同，实付合计仅用于核账。
- D-P02 三组前五轮均通过，第六轮首次失败。O、A 交付了内容或版本有误的文件，AB 缺少交接文件。第七轮快照也未通过。D-P01 首批 O 第六轮同样漏交。保留失败方式差异，现有记录不足以认定或排除 AB 导致系统性退化。

## 证据索引

- 交接包中的 `evidence/ledgers/v212/runs/campaigns/*/trials.csv`、`evidence/cache-sandbox/regraded-trials.csv`、`evidence/cache-sandbox/regraded-rounds.csv` 和 `evidence/budget.json`。
- 仓库中的 [第二轮交接](https://github.com/JadeeJacson/token-efficiency-agent/blob/0d9f7ec/docs/adr/36-selfset-calibration.md)、[缓存方案](https://github.com/JadeeJacson/token-efficiency-agent/blob/0d9f7ec/docs/adr/38-cache-history.md)、[RM512 结题](https://github.com/JadeeJacson/token-efficiency-agent/blob/0d9f7ec/docs/research/rm512-closeout.md) 和 [RC1 报告](https://github.com/JadeeJacson/token-efficiency-agent/blob/0d9f7ec/docs/controlcode/round1-release.md)。
