# TEA V2 合并开发版 · runtime-next.2-reuse

本分支把原 V2 和 Context Reuse dev.1 合并到 runtime_next。请从仓库根目录运行。数据在本地准备，见 [来源和许可](SOURCES.md)。旧批次按原提交审计，不要跨代码版本或数据安装方式续跑。离线和模拟 API 验证记录不代表真实模型成绩。

## 首次准备题库

使用 Python 3.12。在仓库根目录执行下面两种方式之一。已有完整独立包且直接从解压目录运行时可跳过本节。

```powershell
python prepare_v2.py --zip ../TEA-V2-Unified-20261221.zip
```

也可直接从原作者的公开 GitHub 数据重建。需要访问 raw.githubusercontent.com。脚本只读上游数据，在本机生成工单，逐一核验 118 份历史、任务表、评分表、索引和长度。上游有变化时拒绝安装。下载版生成运行需要的文件，逐题册与完整附录保留在独立包。请仅用于非商业研究，不要提交 bank 目录。

```powershell
python prepare_v2.py --download
```

## Windows 首批

Python 3.12，在run_v2.py 所在目录打开 PowerShell。

```powershell
python -m pip install -r requirements.txt
python run_v2.py
```

把本机原 V2 的 config.toml 复制到当前目录，沿用原 API 环境变量。若没有配置，复制 config.example.toml 为 config.toml，自行核实 flash38 的地址、模型、上下文窗口、价格及 DASHSCOPE_API_KEY。示例价格不会自动更新。日志、配置和输出均留在本地。资料含非商业研究限制，见 bank/licenses。仅在适合处理这些材料的端点运行。摘要长输入要确认端点可容纳，原命令默认窗口参数 1,000,000 并不保证服务器支持。

```powershell
python run_v2.py --live --max-cny 15
```

15 元是示例累计暂停线，按本地配置计算，非报价或服务端硬限额。可自行降低。默认同时限制 1,250 次请求和 18,000,000 总 tokens，单条输出上限 4096。默认先跑旧 pilot 90 次，再跑 X 55 次。预计请求数受代理动作影响，正常调用上限 1213，失联重发另计。想先试少量可在首次执行时加 --max-new 5。正常完成自动审计并生成 eval-runs/local/v2-first-results.zip，内含模型回答和用量，私下分享前检查。可中途暂停，如原目录存在用下方命令继续。

```powershell
python run_v2.py --live --max-cny 15 --resume
```

如果触及累计预算，需要自行调整对应上限 --max-cny、--max-total-tokens 或 --max-requests。若提示失联，先核对账单，再决定是否在原模块入口使用 --charge-unknown。窗口预检使用保守字节上界，不能靠增加费用越过。更改模型、窗口或代码会改变指纹，应另开目录。导出盲审材料用以下命令。

```powershell
python -m runtime_next.blind eval-runs/local/v2-first eval-runs/local/v2-review
```

只给评审 review.jsonl，保密 private-key.json。T 保持原三项盲评。X 每条按 rubric 顺序给 checks 填 0 或 1 并写 notes。X 的 automatic、strict 和 comparisons 只统计精确题，pending_review 是需盲审的开放答复数量，review_failed 是未正常生成的开放答复数量。摘要失败时该试次失败，不会向主模型泄露参考答案。无自动开放题总分。不同场景分别报告，成本包含同试次的笔记和所有回答。

## 统一入口

|--panel|旧题|X|总试次|
|---|---:|---:|---:|
|unified|pilot 90|55|145|
|unified-all|expand 274|826|1100|
|unified-anchor|anchor 18|22|40|

原 pilot、expand、repeat、anchor 可单独使用。启动脚本仅运行 unified。新面板可传 --groups X 仅执行新增部分。如果刚跑完原 pilot，使用下方命令避免重复。此方式保留原始结果目录，手动压缩该目录即可。

```powershell
python -m runtime_next --panel unified --groups X --live --profile flash38 --max-requests 140 --max-total-tokens 10000000 --max-cny 10 --out eval-runs/local/x-first
python -m runtime_next --audit eval-runs/local/x-first
```

扩展含首批重叠材料，不能把两批当独立样本。预览全量用 python -m runtime_next --panel unified-all。全量正常调用上限 5091，先根据首批费用决定预算。离线命令如下。

```powershell
python -m unittest runtime_bench.checks runtime_next.checks field_artifacts_checks
python -m runtime_next --panel unified --offline --out eval-runs/local/proof
python -m runtime_next --audit eval-runs/local/proof
```

## X 上下文复用

独立包中的 bank/private/catalog.md 为含答案的逐题册，切勿作为模型输入。118 个快照包含 89 份基础历史和 29 份缺审批前缀。每快照一题严格核对，89 个另有开放续做题，共 207 题。长输入包括工具回传与组合阅读，没有自然 100K 学习对话。原工程任务 C 测实际工具流程，X 的工程题测只读历史状态。输入经消息模板重计，不能直接沿用历史计费数。

首批按确定性规则取 C4、C6 各一个接近阈值的来源并保留审批前后切点，另取长短教学和跨会话各两个、写作一个、中文和数学组合各一个。11 个快照，每臂 20 个问题。search 以词面检索为对照，mixed 交替选检索块和近期块，历史上限 16384 字符。plain、state、revision 沿用原 V2 提示主体，摘要时隐藏下一问，保留末块原文，其余压到 240 字符，每个切点每臂只生成一次笔记。两题独立请求。三种摘要之间可比较提示，已知问题的检索与盲摘要只能比较整体方案。全量另有 tail 和 edges，完整原文 full 仅进稀疏 anchor。选臂轮换顺序，暂停续跑和未知费用沿用 V2 账本。运行时只发送选定的历史、任务和必要工具信息，不发送本地判分字段。离线答案用于连通性检查，不能说明模型效果。
