# 工程横评准备 · 2026-12-21

## 先定比较对象

1. **机制实验**使用 runtime_next，同一个执行器上单独切换提示、裁剪、规划、编辑、委派。可归因范围以每组变量说明为准。
2. **完整系统**使用独立且重置的 TEA、Pi、DeepSeek Harness 工作区。锁定相同模型快照、推理档、计费方式、请求与金额上限、墙钟上限、网络、依赖和输入。记录每个 Agent 的版本、工具和插件。若模型/权限无法对齐，标为系统组合结果并分表。每题每臂新会话，同一题两次修订保留该题原会话。轮换顺序，预算达限、拒绝、超时和空交付全部保留。
3. **公开基准**先冻结小样本校验流程，同一批题由各系统独立交付，使用官方评分器，报告数据版本、样本覆盖和未评原因。调试过的题保留开发标签。禁用对答案、参考补丁、评分文件和其他臂产物的访问。正式跑分使用另外冻结的集合。

当前完成了受控评测、实物任务生成与验收、公开数据的输入投影和预测导出。暂未执行外部系统、官方题库或排行榜提交。桥接脚本不替外部 CLI 设置计费或沙箱，不把终端输出假定成完整用量。完整横评前还需隔离运行器、按端点统一计量和超限中止。没有预算边界时只做离线检查。

## 三个真实文件任务

在独立的临时目录启动。只把任务目录及本轮打印的要求交给被测系统，评测仓库与后续指令放在外部。任意步失败都要记录。首步未过则第二步记前置失败，整题失败。损坏文件也记失败。下例将 slides 换为 article 或 repo 可切换任务。

```powershell
python -m field_artifacts init slides eval-runs/local/desk-a
# 交付第一版后
python -m field_artifacts check1 slides eval-runs/local/desk-a
python -m field_artifacts advance slides eval-runs/local/desk-a
# 交付第二版后
python -m field_artifacts check2 slides eval-runs/local/desk-a
```

| 实物 | 首轮 | 追改与坏例 |
|---|---|---|
| brief.pptx | 保留三页可编辑文本，修正样本与结论 | 交换前两页且保留修订，增加下一步。另需盲审主题一致性、遮挡与版面 |
| story.md | 更换标题、地点、视角，保留引语和时间 | 再改时间，以引语收尾。另看姓名泄漏、叙事与自然度 |
| Python + env | 改公开端口，保留监控、注释、快照和 CRLF | 评测端插入 owner 并发变更，再次迁移时保留。按全部文件逐字节验收 |

每个系统从同一初始夹具复制一份。三例用于联调，不足以排名。目录库存检查严格，日志、临时依赖和 Agent 会话移到任务目录外。对 PPTX 仅检查可编辑文字、页数、标题与内容归属，不能发现所有视觉问题。

## 参考实现与接入方式

- [Pi 压缩](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/compaction.md) 和 [RPC](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/rpc-commands.md) 将近端内容、压缩边界、摘要和用量分开。此处借鉴完整近端轮次与独立摘要记账。未复现其完整会话树。单次输入可按 [CLI 文档](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/cli.md) 使用 pi --print --no-session，连续修订改用独立会话或 RPC。
- [DeepSeek Harness 压缩](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/compaction/compaction-basic/README.md) 支持先裁工具输出再决定是否摘要。这里用 trim+state 验证这一顺序。它只识别夹具的采样行。单次可按 [headless 文档](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/headless/README.md) 使用 dsh --profile headless，从标准输入接收任务。连续修订使用同一题的 session-id，先核对安装版帮助。避免导出包含敏感信息的 stderr。
- TEA 先固定 [仓库入口](../README.md) 的 Mini 或 Control 版本。runtime_next 的离线 oracle 仅供回归，绝不用于外部作答。各 CLI 由独立调度端启动，避免把题面拼接进命令。记录主、摘要、子请求和重试，未核实的价格、缓存和 Token 填空。原生工具差异保留在完整系统表，另做共同权限和工具约束的小实验。

## 公开数据与提交接口

[LongMemEval 原项目](https://github.com/xiaowu0162/LongMemEval) 采用 cleaned 版本，考察跨会话更新、时间与拒答，另用盲审评估讲解质量。首次导入原生 JSON。当前将带日期的历史作为一次完整输入，标注为离线全历史条件，不与在线记忆系统混排。若超出上下文，应单列窗口失败或另开检索条件。官方裁判也可能额外计费。

[SWE-bench 评分](https://github.com/SWE-bench/SWE-bench/blob/main/docs/guides/evaluation.md) 建议先用 Lite 的 test split 调通。把数据集导出为每行一条的 JSONL，固定源 revision。每题独立检出 base_commit，禁止挂载密钥和宿主 Docker socket。用独立受限执行环境运行仓库，收集相对 base 的完整 unified diff，含新增文件，另由 Docker 评分。先做官方 gold 流程健康检查，金标严格隔离，健康检查运行费用不算进 Agent 成绩。

在一个独立的工作目录准备上述数据导出，以下示例从仓库根目录运行。将 SOURCE_REVISION 替换为实际版本标识并用不同输出路径保留各轮。prepare 默认为固定排序取 5 个，--limit 0 取全部。小样本需先检查覆盖。大规模 LongMemEval 应按题分片以控制内存。handoff 只输出白名单字段，一份文本和一份回执模板，严禁把原始数据源交给模型。

```powershell
python -m benchmark_bridge prepare memory memory.json --revision SOURCE_REVISION --out memory.packet
python -m benchmark_bridge handoff memory.packet --out memory-jobs
python -m benchmark_bridge prepare swe lite.jsonl --revision SOURCE_REVISION --out swe.packet
python -m benchmark_bridge handoff swe.packet --out swe-jobs
```

每个系统单独填回执并合并成 JSONL，每题一行。保留 id、sha、base，填 agent、version、model、profile、budget 五个非空字符串（后两者可用冻结配置的标识），status 取 ok、timeout、error、budget。output 对应最终答案或补丁。失败导出空预测。回执保存 usage、amount、elapsed_ms 作为本地证据，导出器不验证这些计量字段，也不执行补丁。重复漏题、错版或同一文件混合系统会失败。

```powershell
python -m benchmark_bridge export memory.packet memory.receipts.jsonl --out hypotheses.jsonl
python -m benchmark_bridge export swe.packet swe.receipts.jsonl --out predictions.jsonl
python -m swebench.harness.run_evaluation --dataset_name princeton-nlp/SWE-bench_Lite --predictions_path predictions.jsonl --max_workers 1 --run_id tea_lite_smoke
```

hypotheses.jsonl 使用 question_id 与 hypothesis，按 LongMemEval 官方 evaluation 流程判分。predictions.jsonl 使用 instance_id、model_patch 与 model_name_or_path。汇总以冻结题数为分母，列成功、失败、超时、基础设施异常、费用和每成功成本。单独标明缺失数据。当前仅在合成样例上验证格式、答案隔离和错版拒绝。
