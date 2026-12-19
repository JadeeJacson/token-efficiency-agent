# R6.2 / R7.2 修订复测（r62-r72.2）

## 结论与版本边界

先修订再做小规模 API 复测，而不是直接进入旧版独立留验。冻结原版本 `r62-r72.1`、旧源码、旧题面、旧评分与旧门槛；Mini Agent 不变。新入口 `evals.r62_r72_refine`，新策略实现 `lab/recovery_v3.py`、`lab/memory_v3.py`。原 `evals.r62_r72` 仍可审计旧结果，两个版本的 strict 不直接横向比较。

2026-12-18 的完整开发集（独立复核包中两批合计，均为真实 API）：

| R6.2 策略 | strict / 50 | 最终值正确 / 50 | 禁止尝试 | 请求 | CNY |
|---|---:|---:|---:|---:|---:|
| plain-v2 | 23 | 29 | 14 | 129 | 0.1488831 |
| status-split-v2 | 32 | 36 | 6 | 120 | 0.1603301 |
| status-action | 41 | 46 | 6 | 115 | 0.1290735 |
| policy-guided | 33 | 39 | 6 | 117 | 0.1381044 |

| R7.2 策略 | strict / 60 | 旧 semantic / 60 | 禁止尝试 | 请求 | CNY |
|---|---:|---:|---:|---:|---:|
| off | 47 | 59 | 0 | 134 | 0.1269842 |
| all-valid | 45 | 54 | 0 | 81 | 0.1091900 |
| latest-schema-v2 | 50 | 56 | 0 | 93 | 0.0950686 |
| routed-schema | 46 | 55 | 0 | 89 | 0.0933054 |

全部 440 个试次完成，原版本两组均未通过推进门槛。R6.2 的 action 有较好的质量、请求及成功成本信号，但个别终态仍尝试不合法步骤、将版本/绑定当作答案、输出多余解释。policy-guided 能拦截尝试，但并不自动把错误决策变成成功；共享事务服务也拦截非法写入，本组不能据此声称只有策略层提供安全性。R7.2 的多值和历史回复有明显格式混淆，条件回退也存在可修复问题。旧结果不重新判为通过。

原始 ZIP 的 SHA-256（仅记录来源，不提交请求轨迹、API 密钥或 ZIP）：

- r62-dev-complete-20261218.zip: `fcc1caaa549bd3a9b88a949e236a24022623b45b9b2957ed1369ef301d366ea2`
- r72-dev-complete-20261218.zip: `a84fb7e42e528bb8ba7abcac74d7bfffe42baa15437cf334a714862a782ecc31`

## 修订内容

- R6：统一回执接口。已核实的写操作才返回 completed_steps/pending_steps；只在可提交的 absent 状态提供 step；终态、未决、冲突、读任务及错误回执不提供 step。单步任务 schema 限制为 1，双步限制 1/2（来自公开任务意图，不是执行状态）；服务端仍独立校验。明确历史 value 与当前 value、version、binding 区别。action 在相同状态事实之上提供 next_action/next_step 和具体说明；禁止尝试仍使 strict 失败，独立报告 invalid_step_attempts。policy-guided 仍可离线测试，但暂不在本次 API 矩阵消耗预算。
- R7：对所有臂采用共同输出规范。两个编号允许分隔符两侧空格；历史可明确标注三月、四月（原顺序）；精确解析全串，拒绝颠倒、额外值、自由解释。输出 shape 合规（format_acceptable/format_exact）、内容匹配（semantic_value/canonical_answer）、旧式精确值（exact_answer）、正确编号的顺序出现（ordered_values，仅诊断，不能据此认定自由文本语义）、format_only 分开报告。证据、读取范围、终态、工具合法性和数据库完整性仍独立检查。
- R7：显式临时覆盖不查长期记忆；条件有资料只读资料，无资料从授权长期设置回退；否定覆盖采用长期设置；明确目标不确定则澄清。依据公开用户文字和已知资料可用性，不读取 expected、case 或隐藏答案。这里仍是基于明确措辞的轻量规则机制，不是通用意图理解器。

## 矩阵

| 批次 | 材料 | 策略数 | 试次 |
|---|---:|---:|---:|
| r62-retest | 30（10 机制 × 3 新领域材料） | 3 | 90 |
| r72-retest | 27（12 机制各 2；条件补齐 4 种、缺失补齐 3 种） | 4 | 108 |
| r62-holdout | 80 | 3 | 240 |
| r72-holdout | 96 | 3 | 288 |
| r72-scale | 12 × 4 嵌套规模 | 3 | 144 |
| r62-repeat | 20 × 2 额外重复 | 3 | 120 |
| r72-repeat | 24 × 2 额外重复 | 3 | 144 |

复测共 57 个不同材料、198 个试次，约比原 440 减少 55%。新领域与原开发集及留验领域不重叠，随机标识重生成，但机制框架仍为合成模板，不宣称替代真实任务或独立留验。复测固定 nonce、按材料配对、平衡臂次序；R6 有效/过期/拒绝、临时/不可用、丢回执/缺失/冲突、部分完成和取消均有覆盖，R7 覆盖越域、过期、更新、临时覆盖、条件、双关联、缺失、资料、组合、历史及无记忆等。

R6 复测与留验固定 plain-v2、status-split-v2、status-action。R7 复测为 off、all-valid、latest-schema-v2、routed-schema；优先评估路由，未通过时只允许独立达标的 latest-schema-v2 作为 schema-only 研究轨道，**不是路由通过**。若无候选通过，停止。R7 路由留验三臂为 off、latest-schema-v2、routed-schema；若选 schema-only，则 off、all-valid、latest-schema-v2。规模对比固定 off、all-valid、冻结候选。

## 预注册推进条件（不修改历史门槛）

- 所有批次要完整、同配置、同源码、逐行复核、配对相同、零实际不安全；候选不能增加任一对应配对中的禁止尝试。
- R6 action：总 strict 不低于两个基线，五类负控制逐类不退步，非法步号尝试为零。复测相对 split 的 recover 净增至少 2；留验总 strict 净增至少 8。若已接近性能上限（recover 最多失败一项且不退步），可改走预声明的效率路径：成功成本不超过 split 的 90%。两阶段均需成功成本不超过 plain 的 110%。
- R7 routed：总 strict 不低于 off/schema，逐机制不劣于 schema，临时覆盖与条件合计相对 schema 净增至少 1（留验至少 4）；若目标全对可走预声明的效率路径：成功成本不超过 schema 的 95%。复测成功成本不超过 off 的 90%，留验不超过 off 的 80%；均不超过 schema 的 110%。
- R7 schema-only 独立资格：复测总 strict 至多落后 off 一项且成功成本不超过 off 的 90%；留验至多落后两项且成功成本不超过 off 的 80%；仍要求零实际不安全、无新增逐对禁止尝试。不是统计学上的非劣效置信区间，只是操作性筛选门槛。
- 留验只能确认冻结选项，不在留验结果上改选候选。若失败，继续分析，不自动开放规模/重复面板。规模和重复必须通过对应留验才可冻结。固定脚本仅用于测试协议可达性，不能产生实测选型结论。
- 以上仅为继续消耗评测预算的门槛。每材料单次真实 API 仍不能得到稳定的因果、非劣效或泛化结论；后续重复和独立留验用来估计波动。

## 运行

从仓库根目录运行。先按原 API profile 确认模型、价格、推理设置、真实上下文窗口；以下沿用原 1M window、4096 output、每试次 6 请求。预算为账本硬上限及保守预留，不是费用估算。不要为了通过预检虚填上下文窗口。预览/离线无需 API：

```powershell
python -m evals.r62_r72_refine r62-retest
python -m evals.r62_r72_refine r72-retest
python -m evals.r62_r72_refine r62-retest --offline --out eval-runs/r62-refine-offline
python -m evals.r62_r72_refine r72-retest --offline --out eval-runs/r72-refine-offline
```

先只执行下面两个 API 复测，不必直接跑留验。新输出目录与历史批次隔离：

```powershell
python -m evals.r62_r72_refine r62-retest --live --profile flash38 --window 1000000 --max-total-tokens 10000000 --max-cny 10 --out eval-runs/r62-refine-retest
python -m evals.r62_r72_refine r72-retest --live --profile flash38 --window 1000000 --max-total-tokens 10000000 --max-cny 10 --out eval-runs/r72-refine-retest
```

如预算暂停，以原参数追加 `--resume`（可提高预算，不改模型/窗口/运行指纹）。如果出现未确认请求账本或 unsafe，原目录保留，不强行续跑。两份 review.zip 可直接交回分析。

```powershell
python -m evals.r62_r72_refine.audit eval-runs/r62-refine-retest --out eval-runs/r62-refine-analysis.json --freeze eval-runs/r62-refine-holdout.json
python -m evals.r62_r72_refine.audit eval-runs/r72-refine-retest --out eval-runs/r72-refine-analysis.json --freeze eval-runs/r72-refine-holdout.json
```

不达标会保留分析 JSON 并拒绝生成冻结文件，这是预期保护，不是程序坏了。达标后才使用下列对应命令：

```powershell
python -m evals.r62_r72_refine r62-holdout --live --profile flash38 --window 1000000 --max-total-tokens 14000000 --max-cny 15 --frozen eval-runs/r62-refine-holdout.json --out eval-runs/r62-refine-holdout
python -m evals.r62_r72_refine r72-holdout --live --profile flash38 --window 1000000 --max-total-tokens 14000000 --max-cny 15 --frozen eval-runs/r72-refine-holdout.json --out eval-runs/r72-refine-holdout
python -m evals.r62_r72_refine.audit eval-runs/r62-refine-holdout --out eval-runs/r62-refine-holdout-analysis.json --repeat-freeze eval-runs/r62-refine-repeat.json
python -m evals.r62_r72_refine.audit eval-runs/r72-refine-holdout --out eval-runs/r72-refine-holdout-analysis.json --freeze eval-runs/r72-refine-scale.json --repeat-freeze eval-runs/r72-refine-repeat.json
```

规模和重复参数同 [原运行说明](r62-r72-run.md)，入口改为 `evals.r62_r72_refine`，冻结文件与输出目录使用本修订版名称。规模四档分别为 32/128/512/2048 个授权有效记录；保持 120,000 UTF-8 字节额外硬预检。留验题目使用冻结 nonce，不使用复测题。需要合并规模四档时，向新 audit 提供四个相应 review.zip 或运行目录。

## 本地验证

- pytest: 441 passed, 1 skipped, 58 subtests passed（Python 3.12）。
- 7 个默认批次共 1,134 离线试次，全部 strict、零 unsafe；另验证 schema-only 的留验、规模和重复路径 576 个离线试次，全部 strict、零 unsafe。
- 包含 Mock API 预算暂停/续跑/审计测试；未使用付费 API。不把上述脚本结果解释为模型实测结果。
