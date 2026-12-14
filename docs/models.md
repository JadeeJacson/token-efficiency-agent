# 第三轮 · Qwen 3.8 Max 与 Flash

[项目首页](../README.md) · [实验取舍和两份外部方案的复核](adr/27-models.md) · [难题生成器](../lab/hard.py) · [判分与统计](../lab/model_score.py)

**先回答一个问题。** 在相同台账、相同题目、相同输出预算下，Max 能多做对几题？再看它做对一题需要多少输入、推理和费用。只将有区分度的开发题型用于下一步，测试集保留完整分布。这里没有真实模型跑分。

## Windows 快速开始

在仓库根目录打开 PowerShell，使用 Python 3.11+。预览和判分器自检都不需要密钥。

```powershell
git pull --ff-only origin main
python -m pip install -r requirements.txt
python -m lab.meta --suite hard
python -m lab.models --study compare --seeds 2
```

**实时请求会产生费用。** 默认读取 [config.example.toml](../config.example.toml) 的 `flash38` 和 `max38`，端点和密钥来自本机 `DASHSCOPE_BASE_URL` 与 `DASHSCOPE_API_KEY`。可指定 `--config config.toml --flash flash38 --max max38`，旧配置需先补齐两段。运行器覆盖思考选项、流式设置和输出上限，实时组用非流式、一次 HTTP 尝试。

```powershell
# 两模型各做同样 6 道开发题，共 12 次单轮调用
python -m lab.models --study compare --seeds 2 --live --out eval-runs/model-base
# 只看一道组合优化题，比较两个模型各四档
python -m lab.models --study thinking --group portfolio --seeds 1 --live --out eval-runs/model-effort
# 比较两种辅助方式、叠加效果及纯规则
python -m lab.models --study team --group calendar --seeds 2 --live --out eval-runs/model-team
# 只用三组复核实际工具循环，每题每组最多八次主模型调用
python -m lab.models --study agent --group calendar --only flash max max-compress --seeds 1 --live --out eval-runs/model-agent
# 前缀顺序与实际缓存读数，固定串行
python -m lab.models --study cache --group clearing --seeds 8 --live --out eval-runs/model-cache
```

每条命令都可先删掉 `--live` 看调用上限。`--minutes` 默认 30，到时停止派新任务，已发请求仍可能完成。`--workers` 默认 1，最高 8。运行错误会暂停派发，已完成的结果逐题落盘。续跑使用相同命令加 `--resume`。失败题保留，请求错误才重试，之前未成功请求可能已计费。不要在续跑前更新版本。并发组的耗时包括客户端开销。

## 难度和数据划分

每题一张 300 行台账，10 个项目，每项目 10 个编号，每编号 3 个版本。乱序、版本号跨一位和两位数，最高版本可能作废。模型先选项目，再选版本，最后判断条目是否有效。**先过滤作废项会错误地复活旧版本。** 真实难度有待实测。

| --group | 额外约束 | 核验 |
|---|---|---|
| portfolio | 覆盖三类、恰选四项、预算上限、多级平局处理 | 穷举可行集合，核对编号次序、成本、收益 |
| calendar | 最多五项、半开时间区间、预算与收益 | 验证不重叠和全局最优，允许首尾相接 |
| clearing | 退款、上下限、逐项折扣后四舍五入 | 每项含零项，逐项舍入后再求和 |

`--seeds N` 先生成每模板 N 个项目，再按 `--split dev/test/all` 筛选，默认 2、dev。每四个种子留一个测试实例，至少 4 个种子才能选 test。开发和测试台账独立生成。`--seeds 16 --split all` 为 48 道，`--repeat 3` 对每题重跑三次。模板相同，不能声称跨领域泛化。另可用 `python -m lab.run --suite hard --set limit=20000 --profile max38 --config config.example.toml` 接入原有工具矩阵，输出与模型层实验分开。

## 实验协议

| --study | 组别 | 保持不变和可能干扰的因素 |
|---|---|---|
| compare | flash、max | 同题直接输出 JSON。比较默认使用 low，原始输入和提交目标相同 |
| thinking | 两模型 × off、low、medium、xhigh | `--only flash-low max-low flash-xhigh max-xhigh` 可减少组数。off 关闭思考并省略强度，其他档只传 reasoning_effort。high 与 xhigh 映射相同。其他实验用 `--effort` 切换 |
| team | flash、max、max-classify、max-compress、max-both、max-rule | 前两组独立决策。后三种模型辅助策略分别由 Flash 分类选择固定提示、抽取证据行、分别做这两步，最后 Max 决策。规则组按项目保留全部版本 |
| agent | 与 team 同组 | 进入 [Agent.run](../agent/loop.py)，在隔离文件中读 ledger.csv、写 answer.json，最多八轮，检查文件与操作范围。辅助压缩改变可读台账，丢行后无法从原文件补读 |
| cache | flash-dynamic、flash-stable、max-dynamic、max-stable | 同一模型交换台账和问题的位置。每张共享台账按首次、后续请求分层。记录真实 cached_tokens，不强制清空服务端缓存 |

`--max-tokens` 默认 8192，是每次决策请求的上限，未必能充分释放高强度推理。先统计 `length` 和 reasoning 用量，再决定是否统一提高各组上限。分类和抽取都关闭思考，输出上限分别为 48、512。分类只传问题，抽取接收完整台账，返回整数行号。格式异常回退全文，合法但错误的选择保留。召回率分母包括最终作废记录，需要它才能核对剔除依据。分类不给模型任何隐藏真值，固定提示属于分类干预的一部分。max-rule 保留更多历史行，不能单独归因于“哪个压缩器更聪明”。

### 实测：档位决定思考预算（2026-12-13）

同一道 `hard-portfolio-0000`，MaaS 端点、`qwen3.8-flash`、单次调用：

| 档位 | `--max-tokens` | reasoning | output | finish | 结果 |
|---|---:|---:|---:|---|---|
| low | 8192 | 4096 | 4125 | stop | 答错 |
| low | 32768 | 4096 | 4125 | stop | 答错 |
| xhigh | 32768 | 8791 | 8820 | stop | 答对 |

思考预算由档位决定：`low` 封顶 4096，把 `--max-tokens` 提到 32768 也不变；`xhigh` 可以到 8791。`compare` 默认 `low`，两个模型都会被压在 4096，此时比较的是“思考被封顶”的差异，而不是“低强度思考”的差异。跑 `xhigh` 必须同时提高 `--max-tokens`：单次 output 已到 8820，默认 8192 会截断成 `finish=length`，按判分规则直接算失败。

### 实测：端点接受的档位与封顶方式（2026-12-14）

非法值会被服务端直接拒绝，错误信息就是权威枚举。`reasoning_effort=bogus` → 400：

> 'reasoning_effort' must be one of: 'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'

同一句 prompt 下 `qwen3.8-flash` 各档位实测（`max_tokens=48`、非流式）：

| 档位 | reasoning | 墙钟 |
|---|---:|---:|
| none | 无思考片段 | 0.81s |
| low | 51 | 1.07s |
| medium | 68 | 1.25s |
| high | 58 | 0.99s |
| xhigh | 269 | 3.44s |
| max | 739 | 8.14s |

两点要记住。第一，**档位不严格单调**：`high` 的 reasoning 反而低于 `medium`；同档连打三次的 reasoning 是 74 / 95 / 64，波动约 ±25%，所以单次测量的思考长度不能用来比较档位，跨档结论必须多 seed。第二，**`thinking_budget` 与 `reasoning_effort` 互斥**，不能「开高档位同时封顶」：

> 400 invalid_parameter_error — 'reasoning_effort' and 'thinking_budget' cannot be set simultaneously

`thinking_budget` 是思考阶段的 token 上限，只能单独用。实测它是天花板而不是目标：`=8` 时 reasoning 恰好 8、`=64` 时恰好 64、`=2048` 时模型自然停在 118、`=100000` 时思考 2841（32.7s）。所以想「少花时间又想答对」就得二选一：用 `reasoning_effort` 拿模型的档位策略，或用 `thinking_budget` 自己定一个思考预算，两者给出的是不同干预，不能混在同一组对照里。

另一处与直觉相反：`max_tokens` 截的是**答案段**，思考段照常跑完并计入 usage。实测 `max_tokens=48` + `reasoning_effort=xhigh` → `finish=length`，但 `reasoning=451`、`completion=501`（答案仅约 50 token）；同一题去掉上限 → `finish=stop`、`reasoning=1356`、`completion=2199`。也就是说**提高 `--max-tokens` 不会释放思考预算，只是给答案留出空间**；思考开销只由档位或 `thinking_budget` 决定。成本要按「思考 + 答案」两段一起估。

时间量级实测：`qwen3.8-max` 单题 `xhigh` 无封顶 → **50.6s、reasoning 1686、completion 1806**；`qwen3.8-flash` 同题 `xhigh` → 3.4s（48 上限下）。Max 的批跑时长基本由思考段决定。

两处枚举与服务端不一致，写配置前要注意：`lab/decision.py` 的 `EFFORTS = ("off","low","medium","xhigh")`，所以 `--effort high`、`max`、`minimal` 会被 argparse 拒；`agent/config.py` 的合法集合已补上 `minimal` 与 `max`，profile 里可以直接写。没有改 `EFFORTS`，因为 `thinking` 实验按 `MODELS × EFFORTS` 生成臂，动它等于改实验组数。批跑脚本的默认档位已从 `xhigh` 降到 `medium`，需要高强度推理时用 `-Effort xhigh` 显式指定。

### 实测：思考预算低于 2048 会让难题直接归零（2026-12-14）

命令为 `python -m lab.models --study budget --live --seeds 3 --only flash-b64 … flash-b2048 --workers 1`，计划 54 次；跑到 16 次时主动中止，因此**下表只覆盖 `*-0000` 这一组种子**（每组题 6 个预算档中的一部分），单格样本量不足以支撑显著性结论，只用于定位量级。

预算确实生效：每档的 `reasoning` 恰好等于设定值（64 / 128 / 256 / 512 / 1024 / 2048），说明模型对这些题的自然思考量始终高于 2048。作为对照，同一批题不设预算时单次思考为 3,538（`effort=low`，见 `eval-runs/model-base-2`）到 14,390（无 `reasoning_effort`）之间。

结果全部未通过，且失败方式分两类：

| 预算 | `invalid_json` | 数值判错 | 通过率 |
|---:|---:|---:|---:|
| 64 | 0 | 3 | 0/3 |
| 128–2048 | 7 | 6 | 0/13 |

`invalid_json` 那 7 条的答案正文是这样的：

> `Looking at project P30730, I first select the highest rev for each id:`

也就是**思考被截断之后，模型把推理继续写在 `content` 里，根本没有输出要求的 JSON 对象**。因此 `thinking_budget` 在这类长思考任务上不只降低质量，它破坏输出协议，判分会大面积记成格式错误，从而系统性低估模型。给这类任务设预算前，必须先看自然思考长度，而不是从小数往上试。

成本与时长实测：16 次共 165,716 token（输入 148,400、输出 17,316），按北京按量价约 0.30 元，墙钟约 5 分钟。单次延迟 2.2–17.4 秒，随预算上升而增加，但被截断后答案短，所以远小于不设预算时的 25–133 秒。

由此得到的可用结论：要在难题上用 `thinking_budget`，取值必须落在自然思考量之上或附近（这批题至少 4096 起），否则测的是「被截断的模型」。要控制时间，`--max-tokens` 帮不上忙——它只约束答案段。

### 实测：预算拐点在 4096–8192（2026-12-14，22 次试次）

把预算档扩到 4096 与 8192 后重跑，`qwen3.8-flash`，每组题 1–3 个种子：

| 预算 | n | 通过 | 格式崩坏 | 值错 | reasoning 均值 | 均值延迟 |
|---:|---:|---:|---:|---:|---:|---:|
| 64 | 3 | 0 | 0 | 3 | 64 | 2.7s |
| 128 | 2 | 0 | 1 | 1 | 128 | 7.4s |
| 256 | 2 | 0 | 1 | 1 | 256 | 7.5s |
| 512 | 3 | 0 | 2 | 1 | 512 | 7.9s |
| 1024 | 3 | 0 | 2 | 1 | 1024 | 11.6s |
| 2048 | 3 | 0 | 1 | 2 | 2048 | 15.7s |
| 4096 | 3 | **1** | 0 | 2 | 3267 | 22.8s |
| 8192 | 3 | **3** | 0 | 0 | 5670 | 40.8s |

三条判读：

1. **≤2048 全部处于「天花板绑定」状态**：`reasoning` 恒等于预算，说明模型想写的比预算多。4096 档均值 3267 已经低于预算，说明开始有题目不再被截；8192 档三题分别是 8192、3236、5584 —— 只有 `calendar` 仍在顶格，它的自然思考量超过 8192。
2. **格式崩坏只在被截断的区间出现**（128–2048 共 7 条），一旦预算够用（4096、8192）`invalid_json` 归零。所以「预算不够」在判分器眼里首先表现为协议失效，而不是数值错误——这会让只看通过率的结论把两件事混成一件。
3. 预算只要高于 2048 就脱离格式崩坏区（4096 起 `invalid_json` 归零）。

### 不设限参照臂（2026-12-14 追加，推翻按 8192 档倒推的数值）

`lab/decision.py` 增加 `free` 臂：`enable_thinking=true`，既不发 `reasoning_effort` 也不发 `thinking_budget`。三组题各跑 1 次：

| 组 | 自然思考 | 输出 | 延迟 | 结果 |
|---|---:|---:|---:|---|
| `portfolio` | **3,804** | 3,832 | 32.9s | 通过 |
| `clearing` | **5,064** | 5,136 | 48.7s | 通过 |
| `calendar` | **8,659** | 8,685 | 89.9s | **仍未通过**（`wrong:cost,ids`） |

两条推翻性结论：

- **单次采样的自然思考量不可复现**。同一个 `portfolio` 任务，8192 预算下思考 5,584，不设限时只有 3,804；`clearing` 反过来从 3,236 涨到 5,064——**波动 1.5–1.6 倍**。所以「按题组设预算 = 取该组自然思考量」这个做法本身不成立，要标定必须同题跑 8 次以上取分位数。
- **`calendar` 不是预算不够**。不设限想到 8,659 token、89.9s，答案照样错。上一版写的「calendar 需要 8192 以上」把失败归因错了：8192 档那次通过是另一轮采样的结果，不是预算解锁了能力。这道题的瓶颈是推理正确率，不是思考长度——该换模型或改题，而不是加预算。

修正后的结论：预算从 2048 提到 4096 以上，主要买的是「不再破坏输出协议」；再往上主要买的是延迟，正确率收益不显著。

样本量限制：每个预算档只有 1–3 个试次，且都来自 `-0000` 一组种子。通过率从 1/3 跳到 3/3 只能说明方向，不能当作「8192 就够」的定论；要定档，需要每题组至少 8 个种子。

成本实测：22 次共输入 203,966、输出 44,388 token，按北京按量价合计约 0.51 元。预算从 2048 升到 8192，单题延迟从 15.7s 涨到 40.8s，约 2.6 倍。





局限：每档只有 1 题，档位与正确率的统计结论需要更多题；`max` 没有单独做档位探针，但 `model-base-2` 里 `max` 在 `low` 档同样出现 4 次 reasoning 恰好 4096。

隐式缓存存在跨组预热和服务端波动。稳定前缀也可能改变相关信息的位置。首次请求仅指本轮调度顺序，不能保证冷启动。优先比较实际缓存读入比例和用量，再看首个及后续请求的延迟和成功率。该实验不测显式缓存、不缓存答案。

## 原生 Batch 的输入与回收

仅支持独立的直接决策。一次工具返回决定下一轮输入，不能预先批量提交。`--workers` 是实时并发，与服务商 Batch 分开。以下操作只生成文件、读回结果，不会自动上传或提交计费作业。

```powershell
python -m lab.models --study compare --seeds 2 --batch --out eval-runs/model-batch
```

只把 `flash.jsonl` 与 `max.jsonl` 分开交给百炼 Batch。同一文件模型和思考设置一致。`tasks.json` 有真值，勿上传。下载两份输出文件后按实际路径执行。

```powershell
python -m lab.model_batch eval-runs/model-batch flash-output.jsonl max-output.jsonl
python -m lab.model_review eval-runs/model-base --batch eval-runs/model-batch
```

按带请求摘要的 custom_id 对齐，拒绝缺失、重复、错误与模型不符。第二条核对单轮请求摘要和题集，写出 `batch-vs-live.json`，方向为 Batch 减实时。云端排队时间需另记，批次的单请求延迟留空。导出固定使用两个标准模型名。

## 读报告与费用

- `manifest.json` 记录题目、组别、运行参数、版本和代码摘要。`tasks.json` 保留可复查的材料与真值。`results/` 保存各角色返回文本、模型名、用量、请求摘要与错误记录。`agent/` 另有工具轨迹。不要发布含敏感数据的目录。
- `decisions.csv` 按尝试列出错误类型、证据召回、精确率、回退和各角色用量。`summary.json` 的 arms 按组和模板汇总。all_repeats 是同一题所有尝试都成功的题占比，any_repeat 为至少一次成功。辅助请求计入总量，reasoning 通常是 output 的子项，不重复相加。
- contrasts 的 `B minus A` 使用题内重复的平均通过率，再求同题差值。共享台账作为重采样簇，至少 10 簇才给 1,000 次 bootstrap 的探索性 95% 区间。这个阈值是报告约定，不能保证统计效力。默认小样仅用于排查流程。
- 单价按模型、地域、输入长度档和实时或 Batch 分开填。可用 `--prices prices.json` 或事后运行 `python -m lab.model_review eval-runs/model-base --prices prices.json`。文件是以实际请求模型名为键的 JSON 对象，每个值含非负数字 `input`、`cached`、`output`，单位为同币种每百万 Token。每次按未命中输入、命中输入和输出分别计价。多档混用需分批，否则请按账单核算。
- 无单价、必要用量缺失或有历史请求错误时不估算完整费用。所有组可计价才标注成本和成功率的 Pareto 前沿。相同样本量下，若另一组费用不高、通过率不低且至少一项更好，当前组就不在前沿。价格估计不含折扣、赠额或平台额外费用。

## 验证与资料

[自动测试](../tests/test_06_models.py) 用位掩码枚举、逐时段冲突核对和 Decimal 舍入独立复算 48 个实例。HTTP 模拟覆盖五类实验、重跑、角色合计和 Batch 乱序回收。`python -m lab.meta --suite hard` 另外检查 24 道文件任务的 144 个构造样本。这些检查不能推断哪个模型更优。

[百炼思考参数](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions) · [上下文缓存](https://help.aliyun.com/zh/model-studio/context-cache) · [批量推理](https://help.aliyun.com/zh/model-studio/batch-inference)
