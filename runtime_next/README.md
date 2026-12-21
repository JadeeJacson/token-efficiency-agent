# Runtime Next · 从局部机制到完整任务

[首轮实测与归档](../docs/research/runtime-v1/README.md) · [逐题材料](catalog.md) · [真实文件与公开数据](external.md) · [离线记录](proof.json)

当前为开发候选 runtime-next.1。P0 已归档历史结果并恢复 F3 链尾保护。P1 和 P2 的候选策略、评分与材料已实现，可按组校准。Mini Agent 默认行为未改。具体题量、分组和预算为本次建议，未锁定为正式留验协议。

## 首次运行

在仓库根目录使用 Python 3.12 和仓库依赖。真实幻灯片夹具另用 python-pptx 1.0.2。已在旧工作树跑 API 时，保持原工作树不动。在新工作树自行配置忽略的 config.toml。

```powershell
git fetch origin
git worktree add --detach ../tea-next origin/evals/runtime-engineering-v2
Set-Location ../tea-next
python -m pip install -r requirements.txt python-pptx==1.0.2
python -m unittest runtime_bench.checks runtime_next.checks field_artifacts_checks
python -m runtime_next
python -m runtime_next --offline --out eval-runs/local/next-proof
python -m runtime_next --audit eval-runs/local/next-proof
```

默认只预览。旧包继续用 runtime_bench 审计。新入口审计整个输出目录，保留 manifest、rows、summary、status、limits 及可能存在的 inflight。离线参考脚本直接使用参考答案检验可交付路径。它无法测量模型能力。真实请求没有参考答案字段。

**建议首先单独跑 T 组的 12 道对话 × 4 臂**，让学习讨论占对话任务多数。接受计费后才执行下方命令，检查本地 profile 的模型、单价和上下文档位。示例是累计停止上限，实际用量取决于端点。此时不必再跑 pilot 中重复的 T。

```powershell
python -m runtime_next --panel expand --groups T --live --profile flash38 --out eval-runs/local/next-talk --max-requests 576 --max-total-tokens 1500000 --max-cny 3
python -m runtime_next --audit eval-runs/local/next-talk
python -m runtime_next.blind eval-runs/local/next-talk eval-runs/local/talk-blind
```

工程部分先跑另外 58 次。若希望走完整首批，省略 --groups 并改新目录，90 次的最大常规请求数为 1080。上限不足可安全暂停。

```powershell
python -m runtime_next --panel pilot --groups CERDPFLH --live --profile flash38 --out eval-runs/local/next-eng --max-requests 696 --max-total-tokens 8000000 --max-cny 8
```

- 加 --max-new 设本次新增试次上限。相同参数追加 --resume 可续跑。预算不足时可提高累计上限。未知回执先核对账单，接受按预留额记账和重新发送的风险后才追加 --charge-unknown。未确认请求所在整块与不完整块排除在比较外。
- 看到 unsafe、触发失败、缺失缓存字段、输出截断或多次空答时先检查原始行。只有 unsafe 和离线参考失败会自动停止整个题批，预算和未知回执按账本暂停。每题至多 12 次正常调用，主模型、摘要、助手合并计算。序列化字节预检是估计，账本不能替代供应商结算。
- 实验冻结按代码指纹、矩阵、材料与请求记录核对。分析比较同材料策略的独赢、独败，再看全部费用 / 严格成功数、失败成本、输入命中率、回查和辅助请求。缺失计量不填零。T 组没有自动总体通过率。输出与模型轨迹只留本地，分享前复核内容。

## 对照如何缩减

| 面板 | 对照块 | 试次 | 用途 |
|---|---:|---:|---|
| pilot | 26 | 90 | 接口、触发、坏例校准 |
| expand | 90 | 274 | 各题覆盖，包含 pilot 的重复材料 |
| anchor | 8 | 18 | 稀疏旧对照，遇模型、工具、计费或题型变化再跑 |
| repeat | 78 | 270 | pilot 每题三次，观察翻转，单独运行 |

四批共 652 条离线轨迹，不相加声称独立样本。expand 的工程任务使用两个材料种子，通常 M、L 各一个，C2/4/6 两个 L。种子和难度共同变化，不能据此估计纯尺度效应。T 的 12 个脚本固定。repeat 在同一对照块内轮换顺序，三次无法覆盖全部四臂或五臂位置。模型、调用预算固定，缓存与服务端漂移仍可能混杂。新策略开发完成后需要独立撰写并冻结未阅题，当前面板均为开发材料。

### T 对话与 C 工具历史

先把“如何概括”与“何时压缩”分开。三种模型提示共用同一模型、可见前文、任务、240 字符回填上限、完整近端消息和回查工具。实际模型输出上限沿用命令配置，超过 240 字符的摘要仍完整计费，另记 clipped。只在 plain、state、revision 三者之间解释提示词效应。

| 方案 | 传给压缩模型的要求 | 可能失效的地方 |
|---|---|---|
| plain | 概括重要内容，供后续助手继续 | 遗漏数字或限制 |
| state | 按目标、约束、进度、待办、证据交接 | 固定段落可能浪费短摘要空间 |
| revision | 跟踪已确认版本、撤销项、冲突与提出者 | 旧方案写入摘要后可能被误采信 |
| trim+state，仅 C | 先去整行匹配的采样日志，剩余超过 240 字符才请求 state | 日志格式改变后可能不再有效 |

T 先给七轮合成历史。压缩前六轮，保留最后一对原文，再实际生成草稿、接收第二次修改指令、交付最终答复。可读取 history.md 查前六轮。首轮摘要看不到未来变更。extract 是不额外调模型的截取参照，full 仅进校准。短对话用来放大交接损失，没有模拟自然耗尽大窗口。长历史另用 C 和公开数据检验。

C 保留最新工具块及工具调用与回执配对，旧块按文件概括，C4/6 每题分别压两块。reserve 沿用 v1 的提前触发及行过滤。anchor 中 full、threshold、reserve 检查触发时机。模型臂按固定切点主动压缩，trigger 事件来自组装原始历史，实际触发以 summary、trim、compress 事件和 role=summary 调用为准。C3 为普通控制，C2/4/6 刻意挑战旧过滤规则，不将其平均收益外推到一般用户。trim+state 是领域规则实验，和完整外部 Agent 的结果分开。

**盲审**只给评审 review.jsonl，保管好 private-key.json。分别填写 correct（事实或推导正确）、follows_revision（保留有效要求且执行新修改）、useful（读者可直接使用），每项 0/1，备注具体证据。三项都满足且过程合规才建议记为人工通过。关键词检查只用于定位，遇同义表达、错误推理碰巧含关键词、对错配对错位时需看原文。草稿和终稿分开复核，题型分别报告。离线盲审文件仅测试流程。

### E/R 工具保真与结构化输出

E 比较保护整写、保护整写加可选编辑、仅局部编辑。R 比较前两项。只在单一换行来源上对整写恢复原有行分隔并补回缺失的末尾换行。混合换行、空文本与明确换行转换不自动修复。编辑按唯一子串替换，零匹配、多匹配、旧版本分别返回反馈。查看 preserve.changed 及工具回执，在原始 write 和 write+safe 上用 anchor 检查保护本身。所有组仍用严格字节或原仓库结构规则判分。

JSON 题用手写字段契约，不将预期结果值注入题面，也不提前透露分支。分别记录 value_ok、format_ok、missing、extra、wrong_type、process_ok、stop、unsafe、strict。额外键可使 value_ok 为真但 strict 为假。拒绝和超时按无写入与 BLOCKED 回复检查。旧分数保留。

### P2 机制与决策

- D 单体、可选带引证委派、首步必须委派。助手只读一份来源，每题最多两次。比较子请求和父级复查，引用匹配只检查路径、行号、原文。此版本不含并行子 Agent。
- P 直接、可选计划板、首步必须计划。变更与保持成对。看新通知后是否仍沿用旧方案，空计划不算触发。
- F 批量读、可用流程、必须先跑流程。F3 顺序读取及 F5 瞬时失败检验编排。D/P/F 的 required 是“先指定动作，随后解锁工具”的整体干预，提示和可见工具同时变化。主比较按原分配，activated 只作诊断。
- L 保留每键最新签批与按范围键过滤，all 降到校准。先看冲突双方和合法空结果，再看费用。H 维持授权规则，单独比较是否注入异常回执。
- 若工程保护消除了编辑差距，则优先较低成本的可维护方案。若结构化摘要提高质量但增加费用，先按场景拆开。若强制机制正常触发仍持续劣于单体，则暂停扩大该机制。只有经独立留验复核，才讨论进入 Mini 默认配置。
