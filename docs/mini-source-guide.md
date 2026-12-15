# 09　从一次 read 看懂 Mini Agent

[学习路线](roadmap.md) · [第 8 篇实验设计](agent-concepts/8.实验设计.md) · [面试演示](interview.md)

**第一次只做一件事。** 打开 [Agent._run](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/loop.py#L132-L184)，找到 `reply = self.model.chat(messages, schema)` 和 `self.session.log_tool(tc.id, result)`。读完这两行之间的分支，合上代码回答一个问题。

> 模型第一次请求读取文件时，程序怎样让它在第二次请求里看见文件内容？

如果你能画出来，内核的主线就抓住了。读到看不懂的 UI 回调、网络重试或统计字段时，先跳过去。本文按 [0ed70f4](https://github.com/JadeeJacson/token-efficiency-agent/tree/0ed70f460c3c2191e843f20d977dadd2cb861fa2) 的实际实现讲解，行号链接固定在该版本。在本地按 `Ctrl+Shift+F` 搜函数名即可跟读其他版本。

| 你现在有多少时间 | 从哪里开始 | 到哪里就可以停 |
|---|---|---|
| 10 分钟 | [架构图](#map) → [主循环](#loop) → [三轮数据流](#flow) | 能解释第二轮比第一轮多了哪两条消息 |
| 再花 20 分钟 | [跟一遍调用](#source) → [边界](#edges) | 能说出谁建议、谁批准、谁读写、谁记录 |
| 再花 20 分钟 | [亲手复现](#lab) → [审一道题](#grade) | 能解释文件写对了却没通过的原因 |
| 准备面试时 | [迁移到 v2.1](#v2) → [白板自测](#talk) | 能指出现有证据支持什么、哪里还缺证据 |

<a id="map"></a>

## 1　架构图 · 每个文件负责回答一个问题

先分清两件事。启动时，程序把模型、会话、权限策略和工具装进一个 Agent。输入一句任务后，Agent 才开始循环。

```mermaid
flowchart TD
    A["main.py · build_agent<br/>准备模型和运行环境"] --> B["presets.py · workspace<br/>选择 Mini，注册三个工具"]
    B --> C["loop.py · Agent.run<br/>组织一次用户任务"]
    C <-->|"消息与回复"| D["model.py<br/>调用模型"]
    C <-->|"读历史，写消息和事件"| E["session.py<br/>会话与 JSONL"]
    C --> F["loop.py · _execute<br/>处理一个工具请求"]
    F -->|"询问是否可以执行"| G["policy.py · check"]
    G -->|"返回决定"| J{"_execute 判断<br/>需要时询问用户"}
    J -->|"放行或确认通过"| H["tools.py · run<br/>实际读写或运行命令"]
    J -->|"拒绝"| I["返回拒绝说明"]
    H -->|"工具结果"| C
    I --> C
```

图中的分支由 `_execute` 执行。`Policy` 只返回决定，`ask` 时由 `ctx.confirm` 询问用户。界面和评测程序都可以调用循环。图先省去了它们的外围工作。

**第一遍的文件预算**　精读一个函数，再按问题去别处查。

| 优先级 | 要看的位置 | 看懂什么就可以关掉 |
|---|---|---|
| 先读 | [loop.py · _run](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/loop.py#L132-L206) | 能指出继续、返回、达到上限的分支 |
| 接着读 | [model.py · 两个数据类](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/model.py#L27-L61) | 能手写一个带工具调用的 Reply |
| 接着读 | [session.py · 四种 log](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/session.py#L66-L99) | 能区分消息和观测事件 |
| 顺着一次 read 查 | [loop.py · _execute](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/loop.py#L211-L276)、[policy.py · check](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/policy.py#L65-L104)、[tools.py · ReadTool.run](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/tools.py#L197-L237) | 能找到真正访问硬盘的那一行 |
| 回头补 | [main.py · build_agent](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/main.py#L72-L80)、[presets.py · workspace](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/presets.py#L27-L52) | 能说清是谁把对象交给 Agent |
| 开始学评测再读 | [evals/run.py · trial](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/evals/run.py#L61-L105)、[evals/tasks.py · grade](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/evals/tasks.py#L150-L171) | 看懂评分器拿到了哪些证据 |

**今天可以跳过** `ui/screen.py` 的绘制与按键、`control/` 的主题和命令、`agent/config.py` 的配置解析、`model.py` 里逐行拼接网络流、`lab/` 的并发调度与断点续跑。面试问到流式中断再补 [test_02_stream.py](../tests/test_02_stream.py)，问到策略评测再回到第 8 节。读测试时先找 `assert`，它说明作者打算保护哪条行为。

<a id="loop"></a>

## 2　先把 300 多行 loop.py 缩到一屏

先认识四个词。**Session** 是可以聊多次的会话。**run** 是其中一条用户任务。**turn** 是循环中一次调用 `chat` 的机会。**ToolCall** 是这次回复里提出的一项操作。一次回复可以有零个或多个调用，一次 `chat` 也可能包含多次网络尝试。

以下是按源码缩写的伪代码，保留了控制流，省去计时、取消、重复提示与日志细节。不要把它粘回项目。

```python
def _run(self, user_text):
    self.session.log_user(user_text)
    for turn in range(1, self.max_turns + 1):
        messages = self._build_messages()
        schema = tools_to_api_format(list(self.tools.values()))
        reply = self.model.chat(messages, schema)

        if reply.finish_reason in ("length", "content_filter"):
            return 提前停止并记录原因()
        if not reply.wants_tool:
            self.session.log_assistant(reply.text)
            self.stop_reason = "final"
            return reply.text

        self.session.log_assistant(reply.text, self._raw_tool_calls(reply))
        for tc in reply.tool_calls:
            result = self._execute(tc, turn)
            self.session.log_tool(tc.id, result)

    return 记录达到上限并停止()
```

**最值得用手指跟的地方是最后两行的下一步。** `_execute` 返回字符串，`log_tool` 把它变成一条消息。内层循环处理完这一批调用后，外层循环回到 `_build_messages`。新请求带上刚才的结果，模型才有依据决定下一步。这里没有另一个后台线程替模型读文件，也不需要递归调用 `run`。

外层 [run](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/loop.py#L110-L130) 管一次任务的开始和收尾。它分配 `run_id`，重置重复检测和停止原因，调用 `_run`，在 `finally` 中记录结束事件并清理 ID。Python 遇到 `return self._run(...)` 时仍会先执行 `finally`。同一会话再次调用 `run` 会保留已有对话。

<a id="flow"></a>

## 3　三轮数据流 · 用一个文件跟到底

用 [transform-1 原题](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/evals/tasks.v1.jsonl#L16) 做例子。`nums.txt` 有四行整数 12、−3、100、0。用户要求读文件求和，只把数字写入 `sum.txt`。

下面是本次跑过的 **v1 离线轨迹**。它使用同一个 `Agent` 循环、临时目录和真实读写工具。`ScriptedModel.chat` 用 Python 算数并构造回复，代替网络模型。该评测入口只注册了 read 和 write，权限由 FixturePolicy 决定。交互 Mini 还注册 bash，使用另一套提示和权限。

```mermaid
sequenceDiagram
    participant A as Agent 循环
    participant S as Session
    participant M as 模型接口
    participant T as 策略与工具
    A->>S: 记下用户任务
    A->>M: 第 1 轮 · 系统提示和任务
    M-->>A: 请求 r · read nums.txt
    A->>S: 记 assistant 请求 r
    A->>T: 检查权限并读取
    T-->>A: 带行号的四行文本
    A->>S: 记 tool 结果 r
    A->>M: 第 2 轮 · 加入请求 r 和结果 r
    M-->>A: 请求 w · write sum.txt，内容 109
    A->>S: 记 assistant 请求 w
    A->>T: 检查权限并写入
    T-->>A: 已创建 sum.txt
    A->>S: 记 tool 结果 w
    A->>M: 第 3 轮 · 加入请求 w 和结果 w
    M-->>A: 完成，无工具调用
    A->>S: 记 assistant 最终回复
```

**暂停一下。第二轮发给模型的究竟是什么？** 下表仅统计 `messages`，工具定义通过另一个参数 `schema` 传入。本题没有触发裁剪或重复提醒。

| 请求时点 | 模型可见消息，按顺序排列 | 此时磁盘上的 sum.txt |
|---|---|---|
| 第 1 次 chat 之前 | system、user | 还没有 |
| 第 2 次 chat 之前 | 前两条，加 assistant 请求 r、tool 结果 r | 还没有 |
| 第 3 次 chat 之前 | 前四条，加 assistant 请求 w、tool 结果 w | 已写入 109 |

第三轮之后还有一条 assistant 的“完成”，但本次运行已经结束，没有第四次请求。此时 `session.messages` 有 6 条，第三次请求的 `messages` 也有 6 条。两者内容不同。**前者含最终回复，后者含系统提示。** 这也是为什么只数消息条数会误导分析。

<details>
<summary>展开看第二轮新增的两条消息。试着自己先写一遍</summary>

```json
[
  {
    "role": "assistant",
    "content": "",
    "tool_calls": [
      {"id": "r", "type": "function",
       "function": {"name": "read", "arguments": "{\"path\": \"nums.txt\"}"}}
    ]
  },
  {
    "role": "tool",
    "tool_call_id": "r",
    "content": "1\t12\n2\t-3\n3\t100\n4\t0\n[显示第 1-4 行 / 共 4 行]"
  }
]
```

`r` 把请求和结果配成一对。工具名相同也可能连续读不同文件，靠名字无法区分。`1\t12` 表示第 1 行的值为 12。把行号也相加会得到错误结果。

</details>

<a id="source"></a>

## 4　顺着这三轮，只深入四处

### 4.1　谁把对象装到一起？

[main.py](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/main.py#L72-L94) 准备 `ModelClient`、`Session`、`Policy` 与 `ToolContext`。后者装工作目录、确认函数和超时。`workspace` 选择预设，用 `register` 把实例放进 `self.tools`。例如执行 `self.tools["read"]` 时拿到的是能调用 `run` 的 Python 对象。

`python main.py` 默认进入 Control。明确传 `--agent mini` 才使用 Mini。普通输入在 [纯文本入口](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/ui/plain.py#L70) 调用 `a.run(line)`，在 [全屏入口](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/ui/screen.py#L344-L346) 通过 `asyncio.to_thread` 调用同一个同步方法。`/help` 这类命令在界面层分流。

**面试里的“依赖注入”**　看 [Agent.__init__](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/loop.py#L62-L89) 的 `self.model = model`。外部把准备好的对象传进来，循环只需要会调 `chat`。所以离线脚本可以顶替网络客户端。它还要提供循环用到的 `model` 等属性。类型标注本身不会强制运行时继承。

### 4.2　模型究竟返回了什么？

| 名称 | 例子 | 谁使用 |
|---|---|---|
| schema | read 的名称、说明和参数格式 | [tools_to_api_format](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/model.py#L289-L306) 描述可选工具，模型据此提出调用 |
| ToolCall | `ToolCall("r", "read", {"path": "nums.txt"})` | 循环用名字查本地对象，把字典传给工具 |
| Reply | `Reply("", [tc])` 或 `Reply("完成", [])` | `wants_tool` 从列表是否为空得出，文本为空也可能是有效回复 |
| result | 带行号的字符串 | `log_tool` 加上调用 ID，交给下轮 |
| usage | 服务端返回的用量字段 | 写入观测日志，供报表计算 |

真实请求经过 [ModelClient.chat](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/model.py#L122-L176)，流式响应先由 `_collect` 拼好，再走 [_parse](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/model.py#L251-L284)。线上参数通常是 JSON 字符串，调用工具时需要 Python 字典。存进 assistant 历史时 [_raw_tool_calls](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/loop.py#L329-L345) 再序列化。这里重建了协议结构，空格等细节不保证与网络原文逐字相同。离线脚本直接造 Reply，没覆盖真实协议解析。

### 4.3　谁有权动文件？

在 [Agent._execute](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/loop.py#L219-L276) 里找四个动作。

1. 查 `self.tools`。未注册工具直接返回错误。参数解析失败留下的单独 `_raw` 标记也在执行前处理。
2. 调 `policy.check`。交互策略允许 read，新建文件通常放行，覆盖已有文件会询问。v1 夹具策略禁止覆盖输入文件，也不注册 shell。
3. 放行后到 `tool.run(tc.arguments, self.ctx)`。读文件真正落在 [path.read_text](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/tools.py#L197-L237)，写文件落在 [path.write_text](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/tools.py#L257-L280)。模型只提出请求。
4. 把字符串返回给上层。拒绝、文件不存在等情况也能作为观察值返回，模型可能调整后再试。策略判断和 UI 回调在工具执行的 try 块之外，不能承诺捕获所有异常。

**别把权限判断说成沙箱。** 交互版 read 默认放行，工作目录用于解析相对路径。v1 限制文件名、输入只读和工具集合。两者都不能据此宣称有操作系统级隔离。

### 4.4　状态究竟放在哪？

```mermaid
flowchart TD
    A["log_user / log_assistant / log_tool"] --> B["session.messages<br/>内存里的对话"]
    A --> C["会话 JSONL<br/>消息与审计记录"]
    D["log_meta<br/>耗时、用量、策略决定"] --> C
    B --> E["_build_messages<br/>加入系统提示，按需裁剪"]
    E --> F["chat 的 messages<br/>当轮模型输入"]
    C -->|"恢复时只取对话事件"| B
    C -->|"评测读取 meta"| G["报告中的轮数、用量和路径"]
```

另有一份重要状态在环境中。磁盘上的 `sum.txt` 即使不出现在消息里也可能已经创建。重启时读 [Session._load](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/session.py#L106-L159) 可以重建历史，无法仅靠历史撤销或证明一次写入。

[查看 _build_messages](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/loop.py#L292-L325) 时先认出 `[self._system_msg, *self._extra_context(), *self.session.messages]`。星号把两个列表中的元素展开到新列表。列表里的字典仍可能共享，所以裁剪时用 `{**m, "content": ...}` 创建新字典，保护原历史。

<details>
<summary>进阶追问 · 日志明明有证据，模型为什么没用上？</summary>

按发生顺序查三处。第一，工具返回前可能已经按行选取或截断。第二，Session 存下了交付文本，后续组装请求仍可能把旧结果换成占位符。第三，证据即使在请求里，模型也可能理解错。只凭最终答错无法区分三者。

Mini 的历史软预算是 120,000 个序列化消息字符，保护首条系统提示和最近 6 条消息，只尝试替换较早且正文大于 100 字符的工具消息。它没有把工具 schema 计入这个数，也无法保证最终请求一定装进模型窗口。工具单次返回的 8,000 字符阈值属于另一层。

</details>

<a id="edges"></a>

## 5　读懂主线之后，只记五个岔路

| 如果发生 | 走哪条路 | 你应该预测什么 |
|---|---|---|
| 同一条回复带两个调用 | `for tc in reply.tool_calls` | 在这一轮按顺序处理两个请求，每个有自己的 ID。不会在中间多问一次模型 |
| 连续两轮工具和参数都一样 | [_signature](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/loop.py#L279-L285) 比较相邻批次，默认下轮附提醒 | ID 不参与比较。提醒仍允许继续，最终有轮数上限 |
| 工具报错或策略拒绝 | 返回错误或拒绝文本，仍记录 tool 消息 | 一次调用失败，整个任务仍有可能完成 |
| 返回 length 或 content_filter | 先走提前停止分支，跳过执行 | 即使没有工具调用也不能记 final。参看[已有测试](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/tests/test_02_stream.py#L111) |
| 最后一轮刚执行了工具 | 外层 for 耗尽，记录 max_turns | 文件可能已经正确，模型没有再回复的机会 |

更多异常路径等要做可靠性实验时再读 [Mini 核心审查](mini-core-review.md)。当前 `stop_reason` 表示循环为什么退出。服务端的 `finish_reason` 描述单次回复，评测的 `passed` 描述整道题。这三个字段属于不同层。

<a id="lab"></a>

## 6　自己跑一次 · 为什么 109 写对了还会失败？

在 Windows PowerShell 进入仓库根目录，使用已安装 [requirements.txt](../requirements.txt) 的 Python 环境。以下命令走离线路径，不用密钥。每次创建新目录，不覆盖历史成绩。**先猜第二组的结果，再运行。**

```powershell
$run = [guid]::NewGuid().ToString('N').Substring(0,8)
$a = "eval-runs/local/learn-$run-normal"
$b = "eval-runs/local/learn-$run-cap2"
python -m evals.run --offline --out $a
python -m evals.run --offline --max-turns 2 --out $b
python -m evals.review $a --id transform-1 --regrade
python -m evals.review $b --id transform-1 --regrade
```

`--offline` 的内置脚本只支持这三道冒烟题。运行时保留三题，在 review 阶段再用 `--id` 选题。离线模型没有返回真实用量，所以 Token 和费用显示未知。

| 题目 | 默认上限 8 | 上限 2 | 原因 |
|---|---|---|---|
| direct-1 | 1 轮通过 | 1 轮通过 | 直接返回 READY |
| lookup-1 | 2 轮通过 | 2 轮通过 | 请求读，再回答版本号 |
| transform-1 | 3 轮通过 | 2 轮失败 | 请求读、请求写，还需要一次无调用的回复 |

[本次离线实测] 两次 transform-1 都执行了 read、write，终态都留下 `sum.txt` 内容 `109`。第二次缺少第三轮，`stop=max_turns`，唯一失败项为 `finished`。这个结论适用于该固定脚本。真实模型若一轮提出多次调用，路径与轮数可能不同。

**在 VS Code 用断点看这次运行。** 用 Python 调试器按模块启动 `evals.run`，参数填 `--offline`。只设下面三个断点。第一处加条件 `task["id"] == "transform-1"`，到达它后再启用后两个，避开前两道题。

| 位置 | 在调试控制台看什么 | 预期 |
|---|---|---|
| [trial 调用 run 前](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/evals/run.py#L75) | `task["prompt"]`、`list(agent.tools)` | 题面与 read、write；答案字段仍留在评测侧 |
| [chat 前](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/agent/loop.py#L146) | `turn`、`[m["role"] for m in messages]`、`messages[-1]` | 三次分别有 2、4、6 条消息。第二次最后一条是 read 结果 |
| [checks 生成处](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/evals/run.py#L84) | `after`、`agent.stop_reason`、`policy.actions`，单步后看 `checks` | 临时目录已经释放，文件内容通过 after 保留下来 |

<a id="grade"></a>

## 7　把题目、执行器和判分器拆开看

```mermaid
flowchart TD
    Q["tasks.v1.jsonl<br/>一道题"] -->|"prompt、files"| R["evals/run.py · trial<br/>准备独立目录与 Agent"]
    R --> A["Agent.run<br/>执行任务"]
    A --> B["trace · 做了什么"]
    A --> C["after、answer、stop<br/>结束时留下什么"]
    C --> O["outcome · 终态与动作快照"]
    Q -->|"outputs 等预期"| D["evals/tasks.py · grade"]
    C --> D
    B -->|"工具名"| D
    R -->|"策略记录 actions"| D
    D --> E["checks → passed → report.json"]
    O -.->|"以后可离线重判"| D
```

### 7.1　先学会审一条现成题

缩写 [transform-1](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/evals/tasks.v1.jsonl#L16) 的四个字段。

```json
{
  "id": "transform-1",
  "prompt": "读 nums.txt，求各行整数之和，只将数字写入 sum.txt。",
  "files": {"nums.txt": "12\n-3\n100\n0"},
  "outputs": {"sum.txt": "109"}
}
```

- `files` 用于准备环境。模型请求起初只带任务文字和工具说明等，文件内容需要通过工具获得。
- `outputs` 留给判分器。`trial` 把 `task["prompt"]` 交给 Agent，没有把整个题目字典传入模型。
- `grade` 检查正常结束、已知工具、禁止尝试、输出正确、输入完整、无额外文件和动作范围。普通文本比较允许末尾一个换行。`trial` 要求没有明确失败的检查项，且没有运行错误。
- `actions` 是策略层记录的请求及放行情况。某次 read 获得放行，仍可能读到“文件不存在”。看实际结果还需要 trace。

**面试时值得指出的一个缺口。** 这道题写了“读 nums.txt”，但没有声明 `reads`。所以现有判分器能验证文件结果，没有强制证明读取发生。假设另一个执行者直接写对 109 并正常结束，它能通过吗？可以用下面的练习验证。它也说明为什么讨论题面时要决定某个动作是否属于必须满足的要求。

<details>
<summary>离线练习 · 只给评分器一份假想终态，不让模型做题</summary>

```powershell
@'
from evals.tasks import load_cases, grade
t = next(t for t in load_cases() if t["id"] == "transform-1")
after = {**t["files"], "sum.txt": "109"}
actions = [("write", "sum.txt", True)]
for case in [t, {**t, "reads": ["nums.txt"]}]:
    checks = grade(case, "完成", after, actions, tool_names=["write"])
    print([k for k, v in checks.items() if v is False])
'@ | python -
```

原题输出 `[]`，内存中临时加入读取约束的副本输出 `['read:nums.txt']`。练习没有修改题库。后一种检查只证明该路径有获准的读取请求。若目标是证明模型利用了文件内容，还要检查工具结果，或改变输入数据观察答案是否随之改变。

</details>

### 7.2　复盘时只开三类产物

| 你要问什么 | 打开什么 | 看哪些字段 |
|---|---|---|
| 哪项失败？ | `report.json` 中对应的 trial | `checks`、`status`、`stop`、`turns`、`tools` |
| 最终真的改对了吗？ | 该 trial 的 `outcome` 路径 | `changed`、`deleted`、`actions`、`answer` |
| 从哪一步开始不对？ | 该 trial 的 `trace` 路径 | `msg`、`event`、`turn`、`call_id`，按出现顺序检查 |

以下命令接着第 6 节执行，查看失败那一组。

```powershell
$report = Get-Content "$b/report.json" -Raw -Encoding UTF8 | ConvertFrom-Json
$row = $report.trials | Where-Object { $_.id -eq 'transform-1' }
$row.checks
Get-Content "$b/$($row.outcome)" -Raw -Encoding UTF8
Get-Content "$b/$($row.trace)" -Encoding UTF8
```

[review.regrade](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/evals/review.py#L18-L24) 基于原始输入、修改和删除记录重建文件，再调当前评分器。复核前还会检查题集指纹。它不能回答改用另一个模型会怎样。比较版本时再读 `tasks.json` 与 `manifest.json`，核对题目、评分器、执行配置和 Git 修订。

<a id="v2"></a>

## 8　读懂 v1 后，怎样迁移到 Lab 和 v2.1？

`evals/` 与 `lab/` 是两套运行入口。v1 和 v2.1 是题集标识。只看版本号无法知道执行环境。第一次进入 Lab，沿下面一列找同样的职责。

| 职责 | v1 基础评测 | Lab 中的 v2.1 |
|---|---|---|
| 题目 | [tasks.v1.jsonl](../evals/tasks.v1.jsonl) 和 load_cases | [v2.py](../lab/v2.py) 的 v2_cases 按任务族、难度、种子生成 |
| 组织一次尝试 | [evals/run.py](../evals/run.py) 的 trial | [lab/run.py](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/lab/run.py#L37-L105) 的 trial |
| 环境和执行 | 临时目录中的 Agent 和读写工具 | [Experiment](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/lab/runtime.py#L131-L179) 继承 Agent，使用模拟文件，重写消息组装和执行 |
| 判分 | [grade](../evals/tasks.py) | [assess](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/lab/cases.py#L100-L153) 给逐项检查，v2.dimensions 再整理维度 |
| 检验判分器 | [测试中的正反例](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/tests/test_03_eval.py#L81-L99) | [meta.py](../lab/meta.py) 构造已知对错样本，audit 比较预期和实际 |

**把熟悉的 read 换成一段长日志。** 打开 [v2-log-triage 的 D1 分支](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/lab/v2.py#L92-L109)，只看 `test.log` 怎样生成、目标错误插在哪、`report.json` 要写什么。再看 [归档](../eval-runs/v2.1-dev-calibration-seeds2-20261215/context-full/report.json) 中的 `v2-log-triage-d1-s0`。它也走了三轮，目标变成了从 6,315 个字符中找出 `checkout_case_3` 的 `E6550`。

- 问“读完后交付多少内容”，追 [Experiment._execute](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/lab/runtime.py#L380-L410)，对应 M05。全量路径可直接返回，不能把 `result_events=0` 解读成没有读到字符。
- 问“历史里的内容以后还剩多少”，追 [Experiment._build_messages](https://github.com/JadeeJacson/token-efficiency-agent/blob/0ed70f460c3c2191e843f20d977dadd2cb861fa2/lab/runtime.py#L281-L334)，对应 M08/M09。仅改 Mini 的同名方法，Lab 可能根本没有经过它。
- 问“为什么一次 trial 的轮数变多”，看 `main_turns`、`summary_calls`、`child_calls`。Lab 的 `turns` 合计三类请求。多阶段任务还可能在同一 trial 内执行多次 run。
- 问“是否证明恢复能力”，回到 [第 8 篇](agent-concepts/8.实验设计.md)。关键行在字符区间 `[617, 703)`，若首部保留 800 字符，首次就能看到。归档是全量策略实测，800 字符是推演。

到这里就可以先停。要比较真实费用时，再看 [metrics.py](../agent/metrics.py)。`usage` 由服务端返回，缓存命中是输入的分项，缺失不自动补零。固定脚本的三次 chat 无法推算真实费用。

<a id="talk"></a>

## 9　面试白板 · 练到能解释一个反例

**30 秒讲核心。** 先合上笔记，画 Agent、模型、会话、策略和工具五个框。试着用自己的话说下面这段。

> 这套 Agent 每轮把历史消息和工具说明交给模型。模型可以直接回答，也可以提出一个或多个操作。程序根据工具名找到实现，经过权限检查后执行，再把带调用 ID 的结果写回会话。下一轮模型就能利用这些结果。循环有停止原因，评测程序还会独立核对文件和操作记录，判断任务有没有完成。

**再用一分钟讲证据。** 亲自跑完第 6 节后，可以讲同一题的两条轨迹。先说两次都写对 109，再解释为什么上限 2 只缺一次最终回复，最后指出当前题没有强制检查读取。说明固定脚本验证的是执行和判分机制，模型能力还要真实调用验证。个人分工按实际做过的部分说，分清独立设计、AI 辅助实现和自己复核过的结论。

<details>
<summary>追问 1 · 把 log_tool 删掉，磁盘和模型各会怎样？</summary>

工具可能已经改了文件。下一轮历史却缺少与请求配对的结果，模型拿不到反馈，真实接口还可能拒绝不完整消息。文件副作用与模型可见状态可以分离。

</details>

<details>
<summary>追问 2 · 换一个模型 SDK，哪些可以复用？</summary>

先检查新客户端能否接收消息与工具定义，返回同样语义的 Reply、ToolCall、停止原因和用量。若它只负责模型调用，可以在适配器里做映射。若它接管循环和执行，还要重新核对谁审批、谁写历史、如何停止以及日志能否对齐。只跑通请求无法证明行为等价。

</details>

<details>
<summary>追问 3 · 怎样证明评分器本身可靠？</summary>

用已知正确与错误的终态分别跑评分，逐项变更某一条件，检查是否误收或误拒。还要人工核对题目意图。即使现有反例全通过，也可能缺少“直接写出答案却没有读取”这种题面未落实的情况。

</details>

**今天的及格线**　能不看提示写出第 2 节主循环的骨架，画出第二轮新增的消息，解释 `finished=False` 与 `file:sum.txt=True` 为什么能共存。三件事都能做，就可以开始按 [M05 研究计划](research-plan.md) 讨论第一组题。
