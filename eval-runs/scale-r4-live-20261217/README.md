# R4.1 冻结基线 · 2026-12-17

[研究报告](../../docs/r2-r4-report.md) · [逐项指标](trials.csv) · [原包校验值](sources.sha256) · [留验规则](../../r4/r4-frozen.json) · [题单](../../r4/catalog.csv)

R4 使用 8 个运行目录，归入 3 份完整原包。完整原包保留在私人文件中。此目录仅发布报告、筛选后的逐项指标及 SHA-256，不包含原始请求、回复、工具参数与返回内容、轨迹、账本和环境快照。公开表可以复算统计量，不能凭它重判原始文件。

| 快照 | 代码提交 | 运行 | 可比运行 | 严格通过 | 候选配对 |
|---|---|---:|---:|---:|---:|
| boundary first + rest | [4ac23f7](https://github.com/JadeeJacson/token-efficiency-agent/commit/4ac23f7e0acc4ae470c463526e4dc18b3c155af2) | 270 | 270 | 269 | 180 |
| orders / state / cache / repo / joint | 4ac23f7 | 606 | 604 | 522 | 406 |
| holdout | [d6bd3ed](https://github.com/JadeeJacson/token-efficiency-agent/commit/d6bd3ed46864352997802a0e4353d7bec8b886e7) | 144 | 144 | 143 | 96 |
| 合计 | 两次提交的运行实现指纹一致 | 1,020 | 1,018 | 934 | 682 |

从仓库根目录运行，Python 3.11+，仅需标准库。默认只读公开表，核对键、分项、费用、配对和路由，打印两类基线的比较。若本机另有全部原件，第二条命令还会验证原件校验值、读取嵌套复盘包并逐行比对公开指标。

```powershell
python -m analysis.r4_baseline
python -m analysis.r4_baseline --originals "D:/private/r4"
```

## 如何读表

- key 由 task_id、repeat、arm 组成。case 与题单对应。seed 为材料种子，slot 从 0 开始。full 是同题基线，paired=1 只标记相对 full 的有效候选行，不能用该列过滤基线。
- valid=1 进入统计。passed 保留原始严格判分。result、compliant、finished、process 分别为产物、合规、正常结束及中间过程。空值表示不适用或已排除，不能当成 0。分项可同时失败。
- raw_tokens 是材料代理计数。input、output、cached 和 total 来自服务用量。cost、main_cost、summary_cost 与 no_discount_cost 单位为元，ms 单位毫秒。缓存输入已包含在 input 内。每成功成本含可比失败开销。
- 两条续跑记录 valid=0。State 的 case 5、种子 2、第 3 次 state 重跑通过，Joint 的 case 68、原始题面、种子 3、第 1 次 state_field 重跑失败。原始行合计 935 次通过，剔除后为 934。不得手工补齐缺失回执。
- 有效行合计 4,713 次请求、47,662,545 Token、¥21.4222。若含重跑及中断前有回执的请求，已知用量共 47,789,763 Token、¥21.5410。另有两笔预占缺回执，实际是否收费未知。后一口径需要私有账本，不能当成供应商结算值。
- 留验四个格子共享 12 个种子。合并格子时以种子为块保留关联；同种子不同题型不作同题重复解释。清单与代码保留在对应历史提交。后续调参另开版本，禁止覆盖这里的原始成绩。
