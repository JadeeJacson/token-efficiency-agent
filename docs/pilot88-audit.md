# Pilot88 的题面、执行路径与规模

当前版本为 `pilot88-dev.2`。对应 [88 项索引](pilot88-catalog.md)和[运行指南](pilot88.md)。本页区分本地验证、能力限制和建议的下一轮实验。

## 1　能确认什么

在仓库根目录运行以下命令，无需 API。

```powershell
python -m evals.pilot.audit --seed 1
python -m unittest discover -s tests -p "test_1?_pilot*.py"
python -m evals.pilot --offline --out eval-runs/local/audit-dev2
```

[独立复算](../evals/pilot/audit.py)按题型从初始文件、题面和模拟交互重算交付结果，再同生成器保存的真值比较。还会核对第一阶段提示、里程碑、公开字段、文件目标和澄清标签。题型已知，复算器可以访问全量原始材料。模型只看到策略交付的内容。该测试能发现生成和判分分歧，不能证明自然语言只有一种解读，也不证明每种策略均可取得所有证据。

本地用种子 1 至 20 检查了 20 × 141 个生成实例，全部复算一致。这些题来自相同模板，不能当作 2820 道独立题。26 个离线机制点另有 52 个检查，不参加语言题的复算。剩下 62 个点在种子 1 下对应 141 个输入。相对首版，92 个输入的题面或阶段说明发生变化，初始文件和最终答案未改变。题面或评分变化也可能影响通过率，应另开目录重跑。

| 问题 | 修订与验收 |
|---|---|
| M02.02 持续故障 | 明确失败后重读一次。只有两次都实际读取 input.txt 且失败才满足次数条件，任意两个工具动作不能替代。 |
| M02.04 有意缺信息 | 明确、可查、需问三种情形独立标注。询问内容要指向环境。问完同轮直接写入时，写入参数尚未获得用户答复，不能算澄清后交付。 |
| M03.04 调用协议 | 四种协议的最终答复都要求 DONE，避免只在部分协议额外限制格式。 |
| M04.03、M04.04 编辑 | 要求保留原字符，说明 LF、末尾无换行、行号不属于原文。按完整文件逐字比对。 |
| M06.03、M15.02、M20.03 分阶段 | 导出的 prompt 是实际首轮指令。stages 保留完整对话脚本，后续要求按阶段加入。禁止写入的第一阶段增加动作检查，后续重写正确不能掩盖提前写入。 |
| M08、M09、M15、M16、M20.02 文件格式 | 明示 JSON 对象、字段名与类型，说明过期记录、有效币种、排除站点和汇总范围。 |
| M11.03 恢复 | 指明须查询 previous。错误的引用加 UNKNOWN 不通过。成功、明确失效和错误交付分别观察。 |
| M12.02 撤销 | 键名精确匹配，版本按数字比较。最高版本撤销时不回退，当前用户指定值优先。 |
| M19.07 自检 | 最终声明为 PASS 或 FAIL。独立交付结果与声明格式分开记，检查后又修改的情况另记。公开检查只看文件结构，不看业务答案。 |

部分对照故意限制能力。例如 M02.04 的 direct 没有 ask，M05.02 的 cut 不能补查，M12.01 的 off 不能读取记忆。它们可以回答系统能力是否值得提供。分析模型选择能力时，要把缺少工具或证据的情况单列。澄清检测使用显式词项规则，边界表达仍需查看原始轨迹。M17.02 的资料干扰是实验变量。

## 2　Lab 能替换哪一层

[运行器](../evals/pilot/__main__.py)显式把策略配置和 Pilot 工厂传给 [run_trial](../evals/engine.py)。后者在有 cfg 时构造实验对象。普通 Lab 默认构造 Experiment，未传 cfg 的文件评测则在临时目录中使用 Agent 和文件工具。终端有独立的预设入口。

| 环节 | 实际生效位置 | 能据此判断什么 |
|---|---|---|
| 运行和调度 | [Pilot.run](../evals/pilot/runtime.py) 调用 [Agent.run、_run、_run_tools](../agent/loop.py) | 共用主循环、工具顺序、历史消息、日志与停止逻辑，Pilot 可追加一次有上限的交付修复 |
| 上下文 | Pilot._build_messages 调用 [Experiment._build_messages](../lab/runtime.py) | 走实验上下文、记忆、计划和提醒，不自动使用 Mini 的默认消息裁剪 |
| 工具和权限 | Pilot._execute 分派自定义工具，基础工具委托 Experiment._execute | 模型操作每个试次独立的虚拟文件。共享部分纯函数和结果存取组件，未走交互终端的完整文件、进程和人工审批路径 |
| 模型和评分 | [Client](../evals/pilot/client.py)、Agent 的 HTTP 客户端、公共 assess 和 [enrich](../evals/pilot/measure.py) | 实时请求走非流式客户端，独立验收再叠加过程检查。离线探针、脚本回放和批次导出各有独立口径 |

[回归测试](../tests/test_17_pilot_audit.py)固定模型动作，检查主循环调用次数、注册的工具和下一轮实际消息。M05.02 的中间证据题首次读取完整返回 2715 字符，硬裁剪后 620 字符，目标信息消失。分页、搜索、混合三种初读也缺失，离线脚本各补查一次后都能看到目标。该结果只说明策略和恢复路径生效，不能推断真实模型会补查。

另一项测试给同一段历史插入 15 万字符的旧工具结果，并在它后面保留六条消息。Mini 默认组装器遮蔽了一条旧结果，Pilot 的 M03.01 完整组保留了原文。两次都没有向外发送数据。对生产入口作结论前，还要用同样的动作与材料在真实临时目录复验。

## 3　从小题扩展到长上下文

默认种子 1 的测量单位为原文字符数，字节单列。只统计生成的初始文件，工具定义、行号、重复读取、模型生成和历史消息另算。

| 维度 | 已测规模 |
|---|---|
| 文件数 | 100 个输入含文件。全部 141 个输入的文件数中位数为 1，最大 39，是合成的工具目录数据 |
| 单文件和总量 | 最大单文件 2574 字符。单题全部文件最多 3686 字符，UTF-8 最多 7886 字节 |
| 代码 | Python 文件最长 2 行，嵌套目录 0 层。当前 [valid_name](../evals/tasks.py) 限制单层文件名 |
| 模拟历史和缓存资料 | 分别最多 2774 和 13009 字符 |
| 生成与轮次 | Pilot 默认每请求 max_tokens 为 2048，普通任务 8 轮，M01、M10.01、M10.03 为 1 轮主模型。辅助请求另记。Mini 默认 30 轮 |
| 软预算 | Mini 默认 120000 个消息 JSON 字符，保护最近 6 条，不含工具定义。Lab 的 budget 默认 4000 个旧工具结果正文字符，在对应压缩策略开启时生效。Pilot 没有全局 1M Token 硬闸 |
| 专项限制 | M05.02 和 M05.05 预览约 620 字符、累计交付 9000 字符。M05.06 最多每页 10 行。M08.04 历史分区 1280 字符。M09.03 触发线为 800 或 1500 字符，或每两段触发 |

[配置示例](../config.example.toml)的 context_windows 是显示用参数。[模型目录](https://help.aliyun.com/zh/model-studio/text-generation-model/)列出的 1M 是上下文容量。每次实验还要核对实际模型、地域和端点限制。只有发送到该模型的请求才有服务端实际 Token 口径，不能把文件字符数、仓库总量、累计用量和单次峰值等同起来。

## 4 R2 和 R3 运行

从仓库根目录使用 Python 3.11+，沿用 [R1 的环境配置](pilot88.md#1准备环境)。R3 版本 `scale-r3.1`，每次最多输出 8192 Token。每个试次最多 8 轮主请求，缓存组另加确认轮数，摘要按块另计。单试次最多 64 个动作。API 失败不自动重试。

[R2 冻结版](https://github.com/JadeeJacson/token-efficiency-agent/blob/77d2a2f17848e86d9e5a1a4cf0826ec8b8d31ad1/docs/pilot88-audit.md#4-r2-和-r3-运行)保留原运行说明。`--round r2` 仍为 29 个输入、85 次试验。重现两批历史配置时，首批 20 次用 `--max-tokens 2048`，余批 65 次用 `--max-tokens 8192`。旧目录不能跨实现版本续跑。

### 题库和离线检查

[R3 清单](../evals/scale/r3.csv)每行给出一份输入的参数和策略。默认种子 1 和默认计数器下，生成的题面、文件、参考解和元数据须匹配逐题 SHA-256。`--export` 把题库写入 tasks.json 和 manifest.json，包含答案，请勿把整个文件交给被测模型。下列命令都不调用 API。

```powershell
python -m pip install -r requirements.txt
python -m evals.scale --round r3
python -m evals.scale --round r3 --export --out eval-runs/local/r3-data
python -m evals.scale --round r3 --offline --out eval-runs/local/r3-check
```

| 默认组 | 输入 | 试次 | 控制变量 |
|---|---:|---:|---|
| state | 14 | 58 | 8/32/128K × 更新、工具同文、撤销、过期重放，另在 32K 移动生产代号至头尾 |
| cache | 6 | 30 | 8/32K × 1/3/6 次追加确认，最终业务答案相同。逐轮核对收据，确认期间禁止工具调用 |
| log、code | 各 13 | 各 46 | 1/2/3/4/8/16/64K 单点查找，另测 4/64K 头中尾的双证据任务 |
| orders | 16 | 60 | 同七档各 10% 例外，另在 4/16/64K 改为 0/50/100% |
| repo | 6 | 12 | 20 文件一层、200 文件一层或三层，分别定位和修改双文件 |
| joint | 2 | 8 | 16K 历史加 16K 订单，10/50% 例外，独立状态与字段回查交叉 |
| batch | 2 | 6 | 10 份各 1/4K 订单，普通读取、自选批量和仅列表读取 |
| 合计 | **72** | **266** | 单次重复最多 2330 次请求，实际以账本为准 |

**尺度口径**　K 指 1024 个原始材料计数单位。默认 mixed-proxy-v1 按中英文、数字与标点估算，不保证等于服务商 Token。可先安装 `python -m pip install tokenizers`，各次命令统一加 `--tokenizer D:\model\tokenizer.json`，使用本地匹配分词器，禁用其截断和补齐。仅按完整行填充，记录目标 k、raw_tokens、max_file_tokens、history_tokens、raw_bytes、分词器指纹。对照相同原始材料，另看服务实际 peak_input、summary_peak、各角色用量、缓存和累计消耗。不要按压缩后峰值重新分组。

**API 分批**　先核实 profile 对应端点、模型、密钥环境变量、窗口和价格。以下仅示范一个服务端总窗口确认为 1,000,000 Token 的环境，元与 Token 上限为本地实验预算示例，各目录独立累计。使用自己的实际窗口与预算。如果有分档价格，须填写覆盖所测档位的保守单价，成本结果按该价格表计算。先跑第一条真实命令，核对后再逐批执行。

```powershell
$common = @('--round','r3','--live','--profile','flash38','--window','1000000','--job-tokens','3000000','--job-cny','3')
python -m evals.scale @common --quick --max-requests 289 --max-total-tokens 4000000 --max-cny 4 --out eval-runs/local/r3-first
```

首批 8 个输入、32 个试次。核实主请求和摘要的模型、用量、命中字段、错误、窗口和费用。首个缓存样本只含一种复用长度，暂不判断回本。若配置与实现不变，在同一 PowerShell 会话运行余批 64 个输入、234 个试次。

```powershell
python -m evals.scale @common --after-quick --max-requests 2041 --max-total-tokens 25000000 --max-cny 25 --out eval-runs/local/r3-rest
```

- `--quick` 取每组首题和全部策略，`--after-quick` 取相同筛选下的补集。`--groups cache` 可单测缓存组，共 30 次，包含在默认集内。`--min-k`、`--max-k` 按原始目标档筛选，带上限时不含无 K 标注的题。默认实例种子 1，顺序种子 42。用 `--seed` 更换实例，用 `--repeat` 轮换同一实例的策略顺序。先单次筛查，再对反转点整组复测。
- `--extended` 只跑额外 25 个输入、77 个试次，最多 638 次请求。含 256/512K 历史、256K 代码与日志、2000 文件 3/6 层和约 10/100/1000 KiB 的源码局部编辑。先离线检查，使用新目录。
- 合并查看两批 report.json 的 `reuse_curve`。先看 pass_delta，再筛 both_pass。费用完整时，`cost_delta = summary_overhead − main_saving`，负值表示已节省。`no_discount_delta` 仅按普通输入价重算同一批请求。trials.csv 的 first_cached / first_input 与 reuse_cached / reuse_input 分别衡量首轮与后续主请求命中。缺失值不能当作零。确认轮数与实际主请求次数分别记录。
- 服务端实际强制上限填入 `--window`。发送前用消息和工具定义的 UTF-8 字节数加模板余量、输出上限、下一轮预留 `--headroom` 做保守检查，可能提前拦截原本能放入的请求。标记 window_blocked，单列排除。每次预占一整个窗口的 Token，金额按窗口输入加最大输出预留。收到有效 usage 后按较高输入价和实际输出结算预算，报告费用另按缓存折扣计算。缺缓存数时费用留空。路由或用量异常保留预占，连续两次请求错误停止。上限依赖真实窗口和正确单价，不替代服务端账单或限额。
- 续跑在原命令加 `--resume`，可提高累计预算。已落盘行不重复请求，未完成试次从头再跑。中断前消耗仍计入预算，相关试次排除配对。内容、模式、模型配置、输出上限、窗口或实现指纹不匹配会拒绝续跑。强制终止后若保留 .running，确认没有同目录进程再解除占用。
- 每个目录只需分享 **review.zip**，含清单、汇总、CSV 和逐行指标。题目、原始请求与回答、完整轨迹和账本留在本地。report.json 中 complete 仅代表行数齐全。核对 all_measured、invalid、excluded_pairs、budget 中的 unknown、missing_requests 和 unassigned。退出码 2 表示需复核。脚本仅验收消息可达性与工作区，不计模型胜率。
- 先逐题看 pass_delta 和失败轨迹。按相同规模、位置、比例与任务比较 token_delta、cost_delta、request_delta、ms_delta，差值均为候选减 full。每成功一次摊销包含同组可判分失败。服务异常和缺失账目单列。批量组同时看 batch_offered、batch_calls、item_reads、parallel_reads，后者是同轮发出多个普通读的轮数。joint 的四臂交互与每组反例见[研究计划](research-plan.md)。不把开发集的单次胜负当作产品默认值。
