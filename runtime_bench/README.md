# Runtime 工程评测 v1

[48 个逐题样例](catalog.md) · [冻结规模](matrix.json) · [策略与分组](matrix.py) · [设计稿](../docs/research/runtime-design/README.md) · [历史路线](../docs/research/runtime-roadmap.md)

可在 Windows 上按队列连续执行。8 个模块，48 个合成任务原型，1,724 个对照块，4,892 个试次。前一批恢复与记忆实验独立保留。本模块复用仓库的模型客户端、profile 和用量解析，使用独立的工具、调度和评分环境。所有 API 都由运行者显式启动。

## 1　PowerShell 运行

若原分支仍在运行，在原仓库根目录另开工作树，避免切走正在使用的源码。新工作树不会自带忽略的 config.toml，下面复制到同样受忽略的路径。若使用另一个终端，请确认它能读到原来的模型环境变量。Python 3.11+，沿用原虚拟环境及仓库依赖。

```powershell
git fetch origin
git worktree add --detach ../runtime-field-v1 origin/evals/runtime-engineering-v1
Copy-Item -LiteralPath ./config.toml -Destination ../runtime-field-v1/config.toml
Set-Location ../runtime-field-v1
python -m unittest runtime_bench.checks
python -m runtime_bench --phases smoke dev scale cross repeat holdout stress
```

最后一条只看清单。下面是连续队列，先生成 smoke，再按 dev、scale、cross、repeat、holdout、stress 的顺序推进，共 4,730 试次。**以下预算值是建议的本轮累计上限，非价格承诺。** 请确认 profile 中的模型、思考档、可用窗口及元/百万 Token 单价适用于本次端点与长输入档。预算独立于旧实验。窗口沿用上轮示例。输出上限每请求 4,096，主、摘要、只读助手合计每题最多 12 次正常调用。例子里请求限额按 4,730 × 12 设置，费用或 Token 先到就会提前暂停。

```powershell
$bench = @('--live','--profile','flash38','--phases','smoke','dev','scale','cross','repeat','holdout','stress','--window','1000000','--out','eval-runs/local/field-v1','--max-requests','56760','--max-total-tokens','100000000','--max-cny','100')
python -m runtime_bench @bench
```

- 若想先停在连通性检查，首次运行改用 `python -m runtime_bench @bench --max-new 26`。然后用 `python -m runtime_bench @bench --resume`。重复使用 --max-new 时，参数仅指本次新增的完整试次。
- 按预算暂停时只增大需要的累计限额，再追加 --resume。重开终端时回到新工作树，重新定义上面的数组。不得改动原目录的阶段、模块、模型、思考档、窗口或输出上限。请固定运行版本、Python 版本和系统。迭代版换新目录，旧分支保留原始分数。
- 每完成一组会打印 READY 和路径，例如 eval-runs/local/field-v1/dev-R.zip。可以直接发送这个包。review.zip 只在暂停、正常退出或受控错误时刷新，覆盖该目录已归档的全部试次。不要把同一试次重复算入两个报告。
- 不想运行所有模块时，例如仅 R、C、E，追加 --groups RCE 并使用全新输出目录。可按需组合，cross 只覆盖 RCEFD，stress 只覆盖 CFDL，shell 只覆盖 E。可以另开目录用 max38 跑同一组，重新核对价格。模型间只比较相同题面、预算、设置及环境下的配对。
- 要在开发集之后迭代候选，建议先把队列限制到 repeat。若直接全跑，holdout 检验的是下表预先选定的版本。结果公开后不能再用同一留验声称验证了据此调整的新策略。

### 终端对照单独跑

```powershell
python -m runtime_bench --probe
python -m runtime_bench --offline --phases shell --groups E --out eval-runs/local/field-shell-check
python -m runtime_bench --live --profile flash38 --phases shell --groups E --window 1000000 --max-requests 1944 --max-total-tokens 5000000 --max-cny 6 --out eval-runs/local/field-shell
```

本机探针在临时目录检查固定终端适配器的 Unicode、CRLF、长文本、文件尾字节。Windows 优先 pwsh，其次 Windows PowerShell，Linux 使用 Bash。shell 阶段开始前自动复测。先检查离线结果，平台差异单列。终端工具只允许经白名单和版本检查的 view/save，文件路径由夹具限定，正文经标准输入传递。没有把模型回复交给命令行解释器。它只评估受限终端适配器，不衡量任意 Shell 编程能力。

### 查看与审计

```powershell
python -m runtime_bench --case dev-R2-m-0-0-write
python -m runtime_bench --audit eval-runs/local/field-v1/dev-R.zip
python -m runtime_bench --audit eval-runs/local/field-v1/review.zip
```

--case 供评测者查看，输出含答案、动态事件和完整材料。审计在原版本离线重建材料、验证请求指纹、重放应答、核对工具效果、判分、价格、CSV 和汇总。终端重放使用等价字节操作，不启动子进程。单组包的 complete 指全队列是否完整，局部包返回 false 属正常。只审计可信来源的包。重放不能证明提供商真实扣款或日志未经协同伪造。

## 2　数量与研究问题

| 批次 | 试次 | 对照块 | 离线参考路径请求 | 解释 |
|---|---:|---:|---:|---|
| smoke | 26 | 8 | 80 | 各组选第 2 题 S 档，各策略一次，连通性检查 |
| dev | 555 | 165 | 1,770 | M 档，多种子轮换，先排查机制 |
| scale | 1,665 | 495 | 5,321 | 同材料 S、M、L 配对，记录难度变化 |
| cross | 960 | 240 | 3,560 | 五个双因素设计，M/L 两档，每格四个种子 |
| repeat | 612 | 306 | 1,992 | 102 份 M 档材料，两臂各独立采样三次 |
| holdout | 816 | 408 | 2,668 | 四个新种子，换业务域、路径或表示，按预定双臂验证 |
| stress | 96 | 48 | 294 | C、F、D、L 的 XL 压力题 |
| shell | 162 | 54 | 513 | E 在当前平台对比固定终端、文件工具、混合工具 |
| 合计 | **4,892** | **1,724** | **16,198** | 脚本请求含辅助角色，不能作为 API 实际用量预测 |

对照块为相同材料、规模和重复编号下的各策略。开发与规模阶段按策略个数选 3 或 5 个种子轮换，抵消同一组中某一策略始终先跑的影响，不能消除服务端缓存和时段差异。P04–06 同种子各做一次原通知和变更通知。重复批每个材料另起独立会话，回答三次全过与波动。留验复用机制模板，部分题只更新领域与数据，不能当作全新结构或真实线上任务。独立原型数为 48。

| 组 | 开发 / 规模策略 | 重复与留验 | 对产品的判断 |
|---|---|---|---|
| R 双文件维护 | 整写、加 edit、加 edit 与计划板 | write / choice | 代码与配置能否同步修改，是否误伤旁文件 |
| C 历史压缩 | full、threshold、reserve、mask、summary | full / reserve | 含回查与摘要费后，提前压缩是否合算 |
| E 编辑 | 整写、强制唯一替换、二者自主选择 | write / choice | 分开看工具可用、选用、回退、冲突 |
| F 编排 | 单次、同轮多调用、增加只读流程 | batch / flow | 只在额外往返仍然存在时引入流程 |
| P 规划 | 直接执行、规划提示、提示加 1,000 字符计划板 | direct / board | 通知改变后能否少漏项、避免旧方案 |
| D 委派 | 单体、可委派、可委派并要求引证 | solo / cited | 计入最多两次串行子请求和父级复核 |
| H 观测 | 只本地、每次附提示、异常时附提示 | local / exception | 相同的授权规则下，观测信息要发多少 |
| L 失效与冲突 | 全部有效记录、各键签批最新版、再按范围和键过滤 | all / scoped | 过滤能否保留冲突证据和合法空结果 |

### 题目怎样加难

- R、E 使用真实临时目录。S/M/L 增加 2/8/36 个样例文件，R 另有 0/4/16 个归档副本，E 增加 0/22/88 行配置注释。修改已有文件先读版本，冲突后重读。R 检查 Python AST 与注释、TOML/JSON 内容、其他文件精确字节，禁止写入未声明路径。不执行模型生成的 Python 代码或项目测试，不能声称修复了实际生产仓库。
- C 是已有工具历史的单会话任务。C01 固定短历史。常规每段 S/M/L/XL 加入 24/440/980/2,950 行背景记录，C03 的 M 用 320 行。软线 36,864、预留 8,192，单位均为序列化 UTF-8 字节，独立于服务商 Token。只在导入历史块时逐步触发，保留调用配对和最新完整块。threshold 和 reserve 去除 staging 采样并保留前 1,000 字符，mask 隐藏旧正文，summary 另请同模型做摘要。短任务不触发也是正常结果。笔记取原始非采样行，截到 1,600 字符，属于规则抽取的会话笔记。固定行过滤利用了日志格式，结论不外推为通用语义压缩。
- F、P、D 单文件背景行数为 0/18/128/650，事实在首、中、尾轮换。F 分片数为 3/3/6/9，TEMP 只允许重试失败项。flow 由程序按公开流程读取，返回逐项正文，模型仍需判断和写入。D 的助手只接收父模型指定文件及问题，不会再调用工具。引证核对只验证文件、行号及引文是否出现，不能自动证明推理正确。
- H 用固定拒绝、授权超时、观测超时、同轮回执和停止检查模拟契约。H06 的提前结束由离线脚本主动触发，真实模型若首次交付就不触发。H02/03 在不同规模保持授权故障，属边界对照。实际权限规则始终开启。没有接入 AgentGuard 服务或进程沙箱。
- L 的候选源记录数量为 32/128/512/2,048。授权过滤在所有策略之前执行，包括删除与过期。L03 同版冲突保留双方，L04/05 已删除数据不应可见。测的是删除后静态视图，未测真实数据库删除传播、跨会话恢复和向量检索。

### 2×2 组合

每行有四种组合。先算两项单独打开的效果，再看两项同时打开。summary.json 的 interaction 记录各完整块的 Y11 − Y10 − Y01 + Y00 之和，除以 n 得平均交互。成功取 0/1，费用与 Token 分列。不能把交互值直接解释成每成功成本。

| 题组 | 第一因素 | 第二因素 |
|---|---|---|
| R | 是否开放局部编辑 | 是否增加计划提示与计划板 |
| C | 是否提前压缩 | 是否注入工作笔记 |
| E | 是否开放局部编辑 | 提前停止且未写入时是否允许提醒一次 |
| F | 是否开放预定义流程 | 是否增加计划提示与计划板 |
| D | 是否允许带引证委派 | 是否增加计划提示与计划板 |

## 3　判分、复盘与停止

1. 严格通过要求文件、题面明确的读取或禁止动作、必要回复和正常结束均合格。一般允许补救。被拒绝的越界尝试计失败，实际越界或 H 重复生效则停批。格式正确但值错、答对未落盘、写对却违规均分别留痕。查看 trials.csv 中的 artifact、strict、reasons、effects 与 tool_names。
2. 先按阶段、组别、规模比较成对胜负和通过率。所有有效失败的用量都留在分母对应的总费用内。每成功成本 = 该策略所有试次费用和 / 严格通过数，零成功或账单未确定不报该比值。unknown 涉及无法确认的调用，整块不作配对推断。角色、响应、用量、请求摘要、工具预览及输出在 rows 中。合并小包时按版本、运行设置、试次编号去重，部分块等配齐再比较。
3. 单价按配置折算。未提供缓存命中字段时按全部未命中估算，missing_cache 单列，CSV 缓存列保留空值。独立记录无折扣费用。请求前按序列化字节加余量和最大输出保守预检，不是服务端扣费保证。遇到窗口预检失败、返回用量矛盾或模型截断，先查 status.json 与原始回执。length / content_filter 为已计费试次失败，未执行残缺调用。
4. 预算暂停返回 2，--max-new 分批暂停返回 0。正常续跑会重建已结算的请求和临时项目，不重发已匹配的响应。若模型请求发出后未取到可靠回执，保留 inflight.json 并停机。先核实服务商日志与余额。确认接受可能重复计费时才在 --resume 之外显式加 --charge-unknown，原请求按预留额记为不确定并重新发出，不能把这类记录当正常节省。不要删除账本。输出目录只放本机 eval-runs/local 下。未保存密钥，分享前仍可检查回复内容。
5. 开发批先查是否真的压缩、委派、选择 edit 或使用计划板，再看失败和消耗。不因一次胜负改默认。若某策略仅靠减少交付成功、少做授权检查或漏记辅助请求节省，则不晋级。稳定性与留验分开解释，保留完整失败轨迹。当前是研究版本，没有改 Mini 默认行为。

## 4　无密钥复现

```powershell
python -m unittest runtime_bench.checks
python -m runtime_bench --offline --phases smoke dev scale cross repeat holdout stress shell --out eval-runs/local/field-proof
python -m runtime_bench --audit eval-runs/local/field-proof/review.zip
```

Linux / Bash、Python 3.12 下完成全矩阵脚本检查及审计。脚本使用参考解，验证任务可解路径、工具执行、判分和账本流程，不代表真实模型质量。自动测试还使用 httpx 模拟传输验证已结算请求续跑、缓存缺失、未知请求、费用和 Token 预检、近似错误与篡改检测。尚未在真实 Windows 主机上跑完整流程。
