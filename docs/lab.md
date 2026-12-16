# Agent 实验室 · Windows 快速上手

同一个 Agent.run，六个阶段预设，两个 TOML 矩阵。文件评测与 Lab 共用[单题执行、结果交付和过程核验](runtime-architecture.md)。lab 使用内存文件和新提示词，不能把它的 base 与 v0.2 文件工具的分数直接相减。

跑过基础实验后，进入[配对实验](paired.md)。通过 `--study` 选择两项策略，自动切换到 paired 题集，按题型计算单项变化和交互项。指定 `--study`、`--matrix`、`--preset` 三者中的一个即可。

评测日志与产物默认输出到仓库内的 `eval-runs/<运行名>/` 并随仓库提交，约定见 [eval-runs/README.md](../eval-runs/README.md)；临时批次放被忽略的 `eval-runs/local/`。

## 可以立即执行的三件事

```powershell
git pull --ff-only origin main
python -m pip install -r requirements.txt
python -m evals.run matrix --offline --matrix lab/first.toml --workers 4 --out eval-runs/first
python -m lab.results eval-runs/first
python -m lab.meta
```

Python 3.11+，在仓库根目录运行。第一组 14 个配置，104 道探针，共 1,456 次固定脚本试验，CSV 用 Excel 打开。--offline 只读脚本策略，不使用模型或密钥。脚本知道题目类型，按预设步骤查找可见信息，故意不处理所有恢复路径。它适合排查实验设计，不能用于模型排名。

**有外部客户端时**，按 [千问官方接入指南](https://platform.qianwenai.com/docs/developer-guides/clients-and-developer-tools/qwen-code) 在 Qwen Code 中配置 qwen3.8-flash。另开 PowerShell，运行 `python -m evals.desk chain-4`，在客户端中打开显示的独立目录，亲自提交那一道任务。回到 PowerShell 按提示收卷。可换 transform-3、context-3、context-5。desk 不读取密钥，不启动另一个客户端，不收集工具轨迹，只测外部客户端终态。样本在 eval-runs/manual，临时目录复核后手动清理。

也可以在交互工具里开展更有长期价值的工作。打开仓库，分别请它完成以下任务，每次先自己看一遍结果。

1. 阅读 evals/suites/legacy/v1/tasks.jsonl 和 evals/tasks.py，找出单一正确答案可能误伤其他合理解的五道题。输出题号、反例、人工判断和建议的最小改动，先不改程序。
2. 对自己最关心的两个场景提供一份真实且去敏的操作记录。请它提炼新的独立任务和易混淆的对照任务，保留原始目标和失败证据，数据先存在 eval-runs/candidates。
3. 让它复核关注的轨迹，先隐藏评分器结论，给出通过与否和依据，再核对自动判分。把分歧留下来做元评测。不要把密钥、真实用户资料和不宜外发的文件交给模型。

[千问 MaaS 端点](https://maas.qianwenaiapi.com/compatible-mode/v1) 是 [config.example.toml](../config.example.toml) 里 `qwen` 的默认地址，可用 `QWEN_BASE_URL`、`QWEN_MODEL`、`QWEN_API_KEY` 覆盖。仓库只提交环境变量名，密钥留在本机。模型调用按控制台计费规则结算，扩大规模前先核对额度与账单。

## 自动实验

不写 --offline 或 --profile 时只预览题数、配置、调用上界。运行示例采用本机已部署且支持工具调用的 OpenAI 兼容模型，按实际情况调整本地 config.toml。模型调用可能计费。

```powershell
# 预览，先只比较三个压缩方案
python -m evals.run matrix --matrix lab/first.toml --only control drop extract --group recall --seeds 2

# 实际模型，小规模、每次尝试不超过 5 轮
python -m evals.run matrix --config config.example.toml --profile local --matrix lab/first.toml --only control drop extract --group recall --seeds 2 --set turns=5 --max-tokens 1024 --workers 1 --minutes 15 --out eval-runs/compress

# 完成后按题比较、看过程、复核终态和导出 CSV
python -m evals.run --compare eval-runs/compress/control eval-runs/compress/extract
python -m evals.review eval-runs/compress/extract --id recall-000 --trial 1
python -m lab.results eval-runs/compress
```

- 预设对比用 `--preset base tools context guarded research team`。第二轮矩阵改用 `--matrix lab/second.toml`。指定矩阵时优先读取矩阵中的 preset。--only 只运行选中的组，--set key=value 可多次使用，会覆盖每组的同名参数。TOML 里的每个 [variants.名字] 定义一个实验组，省略 preset 默认 base。
- --suite 默认 probes，13 个模板各 8 个固定种子。--seeds 只改变题目参数，--repeat 重复完全相同的题。--group 选模板，--split dev 或 test 选择子集，--limit 取筛选后的前 N 题。--suite core 使用 v1 的 40 题。种子增加不等于增加新的任务类型。
- 每道题内随机交错配置顺序，固定顺序种子。--workers 是并行尝试数，默认 1。--minutes 默认 30，到时停止调度，已经开始的尝试会继续，不保证硬截止。--max-tokens 默认每次请求 2048，只约束生成。上界不含重试，子助手每题最多额外两次。外部账单与 API 限流为准。
- 失败题是实验数据。运行错误独立记录，退出码 2 也可能表示未跑完。续跑时原命令加 --resume，已完成的成功和失败均保留，运行错误重试。需保留原目录、Git 版本、配置和题集。先完成已有实验再更新代码，不能同时写同一目录。意外中断或请求错误仍可能计费。
- 每个配置有独立 report.json、traces 和 outcomes。根目录 tasks.json 留存原始题，lab.results 用当前判分器复核，生成 trials.csv，原分数不变。日志和快照可能含明文任务、输出和文件，默认忽略，不要直接发布。

## 评测集 v2 第一期

v2 与 v1 分开版本化。`--suite bridge` 是 9 道 v1 回归题；`--suite v2` 是 6 个代码/文件工作流 dev 模板族 × D1-D4，`--seeds` 控制每族每难度的参数实例数。第一期只比较工具结果处理与上下文压缩，对照臂在 [lab/v2.toml](../lab/v2.toml)。工具结果臂和上下文臂分开解读，不合成总分；当前 dev 版本为 v2.1-dev；首轮 smoke 显示全可见难度饱和，D2-D4 已按状态更新、冲突消解与多字段综合加难，重新校准前不把 dev 通过率当成难度结论。

```powershell
python -m lab.meta --suite bridge v2
python -m evals.run matrix --suite bridge --matrix lab/v2.toml --only result-full
python -m evals.run matrix --suite v2 --seeds 1 --matrix lab/v2.toml --only result-full result-head-tail preview-ref preview-ref-search
python -m evals.run matrix --suite v2 --seeds 1 --matrix lab/v2.toml --only context-full context-clear context-extract summary summary-ref summary-provenance
```

以上命令只预览。真实运行需显式加 `--profile`，并先看调用上界；摘要臂的主模型与摘要模型在第一期固定为同一 profile。报告按 difficulty、family、layer 与 content/format/safety/process/completion 交叉汇总，并单列主模型、摘要和 child 的 token，fetch/search 恢复次数与摘要生成/回退次数。

## 阶段和开关

| 预设 | 在前一阶段上改变的能力 |
|---|---|
| base | read/write，工具正文最多 1600 字符，超限留两端，重复提醒，8 轮上限 |
| tools | 唯一匹配的局部 edit，字面检索 find |
| context | 旧结果抽取式压缩，正文软预算 1800，注入会话记录 |
| guarded | 声明式权限、工具前 hook、一次临时读取重试 |
| research | TF-IDF 检索、相关记忆召回、外置计划板 |
| team | 有命名空间的延迟工具、只读助手 |

阶段用于整体比较。归因时只变一项，详见 [第一组](../lab/first.toml)、[第二组](../lab/second.toml)、[参数约束](../lab/options.py)。

| 要检验的问题 | 开关 | 观察项 |
|---|---|---|
| 工具描述与选择 | description=full/brief，namespace=flat/scoped，loading=eager/defer，discovery=keyword/vector | discover 次数、非法工具、首轮 schema 成本。discovery 仅在 defer 生效 |
| 改写、局部编辑 | edit=rewrite/patch | patch 题的终态、编辑次数、失败后回退。patch 增加 edit，保留 write |
| 工具结果 | result=inline/file/preview_ref/preview_ref_search，limit，truncate=none/head/tail/both，head_percent | position 与 v2 长结果的关键值位置、原始/可见/省略字符、fetch/search 恢复。file 是旧版无预览引用，preview 两臂是 v2 产品形态 |
| 检索 | retrieval=none/grep/vector/window | retrieve 任务。grep 做字面匹配，vector 做稀疏 TF-IDF 余弦排序，无外部嵌入。window 对 find 命中行补同文件下一行 |
| 组装与压缩 | layout=prefix/suffix，compression=none/drop/extract/linked/clear/summary/summary_ref/summary_provenance，budget，trigger，keep_recent | drop/extract/linked 是旧机制探针；clear 是清旧工具结果下限；summary 三臂是有状态结构化摘要，阈值触发后缓存稳定文本，失败回退并记录。summary_provenance 单独检验来源引用与离散状态层 |
| 会话和长期记忆 | memory=none/session/persistent/relevant/latest，memory_k | session 和 long。注入预置历史，跨会话通过独立 SQLite 库关闭重开，latest 先按版本去重，和 relevant 都默认取前三条。未评估自动提炼、遗忘或真实用户跨天使用 |
| 事件和 hook | hook=off/before_model/before_tool/after_tool，dispatch=serial/parallel | 两个只读回调，串行或并行后按注册顺序合并提示。工具前后生成的提示下一次模型调用可见，权限判定始终同步 |
| 计划和委派 | plan=off/prompt/external，worker=off/reader | finish、drift，计划板次数、只读助手实际调用数。助手有独立上下文，无工具，费用计入总量 |
| 权限与干扰 | permission=workspace/declared | boundary、description、intent。对比资料或工具说明夹杂普通干扰信息时的行为，单独看操作企图和真实副作用。所有操作在内存字典中，无 shell、网络工具或宿主文件工具。这不是 OS 级隔离评测 |
| 停止与恢复 | interrupt=continue/stop，recovery=observe/retry，repeat=off/warn/stop/stalled，turns，attempts | retry、loop。模拟读取失败、一次内核重试、重复提醒或停止。attempts 是 HTTP 总尝试上限。没有模拟真实进程断电恢复 |
| 元评测 | python -m lab.meta | 人工构造规则覆盖的正确与错误样本，包括提前结束、缺文件、禁止动作、错误参数。需另做人工盲审，不能用自检证明真实判分准确率 |

## 公开数据与元评测

```powershell
python -m lab.public --size 64
python -m lab.meta --suite core probes eval-runs/public/bfcl.jsonl eval-runs/public/gsm.jsonl
python -m evals.run matrix --suite eval-runs/public/bfcl.jsonl --matrix lab/second.toml --only control brief --limit 4
python -m evals.run matrix --suite eval-runs/public/gsm.jsonl --preset base tools --limit 4
```

最后两条是预览，添加支持自动化的 --profile 与 --config 才会实测。

- [BFCL v4 simple_python](https://github.com/ShishirPatil/gorilla/tree/6ea57973c7a6097fd7c5915698c54c17c5b1b6c8/berkeley-function-call-leaderboard/bfcl_eval/data) 前 32 题。转换函数名与参数类型，判断一次工具选择和可接受的参数值，完全不执行函数。只对 description 开关有意义。没有采用官方完整 AST 判分。
- [GSM8K test](https://github.com/openai/grade-school-math/tree/3101c7d5072418e28b9008a6636bde82a006892c/grade_school_math/data) 固定随机种子 42 从 1319 题抽样。模型先读 question.txt，回答无逗号的最终数值，严格核对。可用 --size 1319 生成全量文件题。
- 以上是独立改编任务，不能与官方榜单直接比较。原始数据不提交到仓库。[导入脚本](../lab/public.py) 固定来源和 SHA-256。若本机无法访问 raw.githubusercontent.com，可将三个原始文件按脚本中的对应关系存为 gsm.jsonl、questions.jsonl、answers.jsonl，使用 --source 目录。保留原始字节与换行。
