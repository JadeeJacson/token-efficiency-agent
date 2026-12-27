# R5A.5 · 原题辅助检索与工具可用性

[222 条输入配置](catalog.csv) · [生成器](suite.py) · [策略](runtime.py) · [配对分析](audit.py) · [测试](../../tests/experiments/test_r5a5.py)

先跑 query 的 36 对。主要问题是用户明确指定的环境、领域和字段在模型改写查询时被丢掉后，保留这一轮的原始指令能否提高严格交付率。上轮在同一批查询上回放，混合检索 Top‑3 从 97/105 上升到 104/105。那次没有让模型看到重排后的工具。本轮用新材料做端到端实测。

## 第一批

在仓库根目录使用 Python 3.11+、原有依赖和 config.toml。下列三条只预览、导出或跑本地校验。导出包含合成题和金标，不能用作模型工具工作区。

```powershell
python -m evals.r5a5 query
python -m evals.r5a5 query --export --out eval-runs/local/r5a5-material
python -m evals.r5a5 query --offline --out eval-runs/local/r5a5-check
```

下面一条会使用真实 API。示例沿用上次的 flash38，运行前确认服务端总窗口仍是 1,000,000，模型、思考档位和人民币每百万 Token 的 input、cached、output 单价与上轮可比。若窗口有变，请按实际值填写。

```powershell
python -m evals.r5a5 query --live --profile flash38 --window 1000000 --out eval-runs/local/r5a5-query
```

默认 --part all 一次跑齐首批 72 个试次。正常请求上界 720 次，总请求硬上限 770，整批 500 万 Token、5 元。上限包括占位余量，不能作为预计费用。默认每轮输出上限 8192，预留 2048，单试次最多 80 个工具动作、500 万 Token、5 元。沿用原有串行预算账本，发送前按完整窗口预留，再据有效用量退还差额。缺少缓存明细时不估算该条费用。

优先查看 report.json 中的 pending、invalid、missing_cost、budget.unknown 和 excluded。完整首批应为 included 72、pairs 36，仍有可能出现真实任务失败。contrasts 中 scope 为 all 的条目给出主比较。先查看结果，再决定是否启动后续各组。

## 分组运行

| 命令 | 输入 | 每个输入 | 默认试次 | 正常请求上界 | 批次上限 |
|---|---:|---:|---:|---:|---|
| query | 36 | 两组各一次 | 72 | 720 | 500 万 Token、5 元 |
| snapshot | 30 | 四组各一次 | 120 | 1440 | 800 万 Token、8 元 |
| availability | 24 | 两组各一次 | 48 | 480 | 500 万 Token、5 元 |
| scale | 120 | 三组各一次 | 360 | 3600 | 1600 万 Token、16 元 |
| confirm | 12 | 两组各三次 | 72 | 720 | 500 万 Token、5 元 |

各批次互相独立。默认总请求上限为本次所选试次的正常上界加 50。快照题每个用户步骤最多 12 轮，目录题每步最多 8 轮。两步题的第二个请求在第一步结束后才进入历史。所有组加起来 672 个试次，不会自动启动下一组。

```powershell
python -m evals.r5a5 snapshot --live --profile flash38 --window 1000000 --out eval-runs/local/r5a5-snapshot
python -m evals.r5a5 availability --live --profile flash38 --window 1000000 --out eval-runs/local/r5a5-availability
python -m evals.r5a5 scale --live --profile flash38 --window 1000000 --out eval-runs/local/r5a5-scale
python -m evals.r5a5 confirm --live --profile flash38 --window 1000000 --out eval-runs/local/r5a5-confirm
```

时间有限时可给 scale 加 --sizes 24 32 48，仅跑 216 次。16 和 64 为同期锚点，可另用 --sizes 16 64 独立补齐。支持 --part first 仅第一个新种子，--part rest 跑另外两个。--repeats 可设 1 到 5，更多重复不会自动放宽批次金额和 Token 预算。每次新实验使用不存在的输出目录。不要把重复键的结果合并。

## 具体对照

### Query 与 Confirm

沿用 R5A 的 hybrid 检索器，即 BM25 与词典概念向量融合。两组使用相同的系统提示、初始工具和权限、动态注册、Top‑3 以及评分器。选择动态注册能与上次 discover 的 hybrid 对齐。这里不混入常驻工具或追加式调用的变化。

- model 只用模型写出的 discover.query。
- joined 在本地把当前用户指令、一个空格、模型检索词拼接。沿用 256 字符总长，保留原题、截掉过长检索词的尾部。空查询和原查询超长仍按无效动作处理。clipped 记录裁剪次数。只读当前用户消息，不拼接历史、工具结果、系统消息或金标。这个做法仅针对受控合成任务。
- 第一次查询后，模型会看到实际的工具排名。评分结束后再对每次实际触发的首查进行两种重排，写入 shadow_gains 和 shadow_losses。重排仅读已有数据，不产生模型请求，不改变原判。跨工具题分别观察两个步骤，复用已有工具时没有新的检索分母。

query 为 64、128、256 三档 × 四种任务 × 种子 1101–1103。同一种子在三档使用相同目标、题面和记录编号，工具集合嵌套，已有工具的相对顺序不变。不同规模共用材料，不能算作独立重复。confirm 为 128 个工具、1501–1503 三个新种子及另三套目标和独立改述，只复核这条查询假设。每题三次，轮换次序。要复核其他固定策略，可对相应组另开目录传 --repeats 3。没有使用 confirm 的结果选择参数。

| 题型 | 用户看到什么 | 判分要点 |
|---|---|---|
| exact | 目标工具全名 | 确切名称是否在模型改写时丢失 |
| alias | 手工改述，不调用排序器同义词表生成题面 | 用语与工具描述不同，检查目标和记录编号 |
| near | 相邻环境的同名字段 | 目录一定包含近似项，选错环境即失败 |
| chain | 两轮依次查询不同资源 | 两次业务查询分别有证据和正确答复，仅在第二轮拼接第二条指令 |
| hot | 固定高频目标 | 检查简单命中时的代价，不额外预装目标 |
| reuse | 同一工具换记录编号 | 可以复用已发现工具，禁止复制旧答案 |
| absent | 明确给定不存在的名称 | 若提供 discover 须以原名查证，不可调用替代项，只答 UNAVAILABLE |
| none | 原样回复指定编号 | 任何工具调用均不合规 |

前四种用于 query 和 confirm，八种均用于 scale 和 availability。手工改述与排序代码分离，普通术语仍可能重合。候选目录只覆盖八类只读模拟资源，不推断真实生产写操作效果。

### Snapshot

C 为源码、L 为日志，2048、3200、3584、3585、8192 五档。种子 1201–1203，阈值以上每档两份需要补查、一份首包证据齐全。固定 R4 的代理计数分界 3584，保持全文、预览、索引和快照回查规则。按 2 × 2 分开检测提示成本和可见性。

| 组 | 回查工具 | 回执可用性说明 |
|---|---|---|
| plain | 始终可见 | 沿用 R5A |
| hint | 始终可见 | 明示全文没有快照，或仅可使用本次 ref |
| gate | 生成快照后下一请求可见 | 沿用 R5A |
| gate_hint | 生成快照后下一请求可见 | 增加同样说明 |

提示作为少量额外文字计入真实用量，不挤占原有证据。比较 hint 对 plain、gate 对 plain，再看 gate_hint 对 gate 和 hint。观察 invalid_recovery、严格合规、额外请求、未命中输入和完成成本。门控不会放宽权限，非法路径、无效快照和同批抢用引用都保留失败记录。判分要求首次写入前两个完整证据行已经返回，最终 report.json 的两个字符串字段正确且无其他键、重复键和额外写入路径。

### Availability 与 Scale

availability 使用 128 个工具、1301–1303 种子。两组都使用 joined 与固定 discover、invoke，模型从回执读取工具定义。guided 仅在系统提示中增加已加载工具可直接调用和复用、相近工具不可替代的说明。观察 invalid_invoke、重复发现、首查命中后能否选对和最终答复。

scale 使用 1401–1403 种子，16、24、32、48、64 档，同时运行 eager 全量声明、model 和 joined。保留 16 和 64 的原因是用同一批新材料确认费用交叉区间。三组对照相同任务、相同服务配置，仍要结合缓存与质量看费用。若不同题型或种子的方向不一致，只报告区间。

## 统计、续跑与异常

原始严格分为结果正确、调用合规、正常完成、过程正确四项同时通过。所有有有效测量的失败都计入比较。模型回答和工具回执分开检查。部分离线脚本会用已知正确调用和答案测试链路，fixture_ok 仅表示契约通过，passed 留空。

- 主指标为配对严格通过率差 delta_pp，另看 wins、losses、seed_delta_pp。首查命中以 first_hits / searches 计算，targets 含未触发发现的目标步骤。还需结合 correct_calls 与 wrong_copy 判断是否卡在调用或答复。shadow 只在同一条查询上模拟排名。
- saved_pct 按两组总费用的比率计算，正值为节省。对比 per_success、请求、输入、缓存命中、输出及 median_delta_ms。三次重复只测同题波动，不把重复当独立材料。先排查遗漏和负例退化，再看三个种子的方向和重复稳定性。少量个例改善不足以更换默认策略。
- 试次原始结果在 trials.csv 和 rows，清单在 manifest.json。review.zip 含清单、报告、行记录和汇总表。原始会话与请求保留在本地。导出题库和运行结果均默认放在已忽略的 eval-runs/local 下。
- 发生预算暂停后在同一条命令末尾加 --resume，保留原 --out，按需上调 --max-requests、--max-total-tokens、--max-cny、--job-tokens、--job-cny。模型、输出上限、窗口、题单、策略和源码不可在续跑时改变。默认连续两次运行异常暂停。硬退出后先确认没有活跃进程并核对账本，再处理遗留的 .running。
- 从试次边界重开，已发送的开销仍留在原账本。出现未归属请求、测量错误、缺少费用或待跑行时，主分析排除同题同重复的整个对照组，单列 excluded，保留原始行。退出码 2 表示有异常或不完整，不等价于模型答错。已记录的异常行不会被 --resume 覆写。中途重跑成功仍可能有未归属开销。
- 需要合并时可传多个同组目录或 review.zip。版本、模型、顺序种子、重复次数必须一致。不同输入分片可合并，拒绝重复试次。示例目录名按实际修改。

```powershell
python -m evals.r5a5.audit eval-runs/local/r5a5-query --out eval-runs/local/r5a5-query-analysis
python -m unittest discover -s tests/experiments -p test_r5a5.py -v
```
