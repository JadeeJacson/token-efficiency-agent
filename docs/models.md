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

**实时请求会产生费用。** 默认读取 [config.example.toml](../config.example.toml) 的 `flash38` 和 `max38`，使用标准百炼接口和本机 `DASHSCOPE_API_KEY`，可用 `DASHSCOPE_BASE_URL` 设置地域。没有交互套餐回退。可指定 `--config config.toml --flash flash38 --max max38`，旧配置需先补齐两段。运行器覆盖思考选项、流式设置和输出上限，实时组用非流式、一次 HTTP 尝试。仅在服务支持自动评测且有相应模型权限时运行。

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

[自动测试](../tests/test_models.py) 用位掩码枚举、逐时段冲突核对和 Decimal 舍入独立复算 48 个实例。HTTP 模拟覆盖五类实验、重跑、角色合计和 Batch 乱序回收。`python -m lab.meta --suite hard` 另外检查 24 道文件任务的 144 个构造样本。这些检查不能推断哪个模型更优。

[百炼思考参数](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions) · [上下文缓存](https://help.aliyun.com/zh/model-studio/context-cache) · [批量推理](https://help.aliyun.com/zh/model-studio/batch-inference)
