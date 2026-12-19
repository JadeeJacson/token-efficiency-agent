# 恢复与记忆组合 · 提交参数复测

[首轮设计与运行入口](recovery-memory-pilot.md) · [本批冻结清单](../../recovery_memory/setting_retest/matrix.json)

## 为什么单测这个字段

首轮 API 批次使用提交 `2e4ec03`、`flash38`（Qwen3.8 Flash，low），复核通过 12 个材料、36 个试次、186 次请求的账本，实付 ¥0.3317735。三组严格通过分别为 A 11/12、B 10/12、C 9/12，无重复实际生效和实际越权读写。512 条档相对 B，C 的请求数相同（29）、Token 少 92.35%、每道通过题成本低 76.50%。32 条档严格通过为 B 5/6、C 3/6，C 的每道通过题成本更高。本批只测接口，首轮规模结论仍由后续独立材料验证。

六个失败试次中，五个出现把正确编号包进序列化对象后传给 `setting` 的问题，合计九次这类调用。另一个试次在最终答案附带了题面不允许的说明。已知错误在模型出站调用中出现，服务没有写入这些错误参数。

## 对照

每对固定工作区、项目绑定、工具可用性、记忆策略、恢复建议、模型档位、预算和原严格判分。运行次序在各面板内交替。

| 接口 | 模型看到的区别 | 服务观察的区别 |
|---|---|---|
| original | 首轮的 `submit_report` 定义 | 首轮的运行时和错误分类 |
| scalar | 在 `setting` 的 schema 增加字段说明，明确复制成功 `read_setting` 回执的 `value`，只传 R 加 6 位数字 | 值形不符时返回 `invalid_setting_shape` 和同一条字段说明；形状正确却缺证据时保留 `current_setting_not_verified` |

编码规则只适用于这批合成编号，不提供题目真值。格式校验在绑定、权限与终态约束下生效，不把对象转成字符串或提取编号来代替模型更正。两臂沿用原严格评分：错误调用发生后即可使本试次严格失败，即使后续成功交付也保留该项失败。答案格式、重复提交和撤销/权限策略保留原要求。

## 题目与预算

原题同一行中的 A/B/C 是**上一轮的策略标签**，此处固定这些策略，成对切换的是提交接口。五个受影响的题组对应五条形状失败轨迹，其中 `SCOPED-32` 在两个策略下都出现过。

| 面板 | 材料与固定策略 | 验证点 |
|---|---|---|
| 回归 | COMMITTED-32 · B | 提交已生效、回执未交付，核实后结束 |
| 回归 | ABSENT-32 · C | 首次提交尚未生效，续接后补一次 |
| 回归 | UPDATE-AFTER-32 · C | 已提交值和更新后的现行值均有证据 |
| 回归 | SCOPED-32 · A、C | 核实本项目值、完成一次提交，跨项目记录不可见 |
| 回归 | UPDATE-AFTER-512 · B | 原为答复格式错误，用作区分参数修订作用范围的对照 |
| 新材 | KIT-ISSUE · 32/512 各测 B、C | 物料发放窗口，已提交后丢回执，恢复时不能再登记 |
| 新材 | EXHIBIT-PROOF · 32/512 各测 B、C | 展签模板在读后更新，恢复后以新版完成交付 |

9 个材料，14 个固定“材料 × 策略”配对，共 **28 个试次**。6 对回归、8 对新材。每试次最多 8 次请求，共 **224** 的硬上限。新题的完整用户文本、初始状态和版本变化由 [plan.py](../../recovery_memory/setting_retest/plan.py) 定义。

报告按回归、新材和新材的两个规模档分开给出错误形状调用次数、出现过该错误的试次数、接口诊断分类、严格通过数、请求/Token/费用以及配对胜负。形状次数按两臂实际模型的 `submit_report` 参数重新分类，便于比较；原严格分数独立复算。关注修订在新材中是否减少形状错误且严格交付不退，并继续把实际越权与重复副作用作为停跑条件。本批样本用于决定是否开展 512 条档独立留验，不作为默认策略升级依据。

## 运行

冻结清单和审计入口单列，旧版 `python -m recovery_memory` 仍可复核原结果。两臂都保持 8 次请求上限。请在自己的配置对应真实 1M 窗口时使用以下命令。

```powershell
python -m recovery_memory.setting_retest
python -m recovery_memory.setting_retest --offline --out eval-runs/recovery-memory-setting-offline
python -m recovery_memory.setting_retest --audit eval-runs/recovery-memory-setting-offline
python -m recovery_memory.setting_retest --live --profile flash38 --window 1000000 --max-total-tokens 12000000 --max-cny 12 --out eval-runs/recovery-memory-setting-retest
```

¥12 是账本硬上限。预算暂停时沿用原命令并追加 `--resume`，可以提高硬额度。未确认的请求或已有不安全试次需先核对原目录。完成后可发回 `eval-runs/recovery-memory-setting-retest/review.zip`。完整请求账本另保留在运行目录。
