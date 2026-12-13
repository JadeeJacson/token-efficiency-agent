# mini-agent

一个用于学习的最小 AI agent：模型 + 循环 + 工具 + 上下文管理，原生 Python + httpx，零 Agent 框架。

**[打开 Agent 实验室](docs/lab.md)** · [离线自检报告](docs/offline-check.md) · [第一组消融](lab/first.toml) · [第二组消融](lab/second.toml)

快速验证：`python -m lab.run --offline --matrix lab/first.toml --only control drop extract --group recall`

**v0.2** · [Windows + Qwen 评测实操](docs/evaluation.md) · [40 道任务](evals/tasks.v1.jsonl) · [阶段路线与面试自测](docs/roadmap.md)

不需要 API Key 的自检命令是 `python -m evals.run --offline`。模型实测需显式指定 `--profile`。

## 快速开始

```bash
# 1. 需要 Python 3.11+（用了标准库 tomllib）
python3 --version

# 2. 安装唯一依赖
pip install -r requirements.txt

# 3. 准备配置
cp config.example.toml config.toml   # 按需编辑 profile

# 4. 把 API 密钥放进环境变量（不要写进文件）
export DEEPSEEK_API_KEY=sk-你的密钥     # Linux / Mac
# Windows PowerShell: $env:DEEPSEEK_API_KEY="sk-你的密钥"

# 5. 跑起来
python3 main.py
```

## 常用命令

```bash
python3 main.py --profile local    # 用 Ollama 本地模型
python3 main.py --resume           # 恢复最近一次会话
python3 main.py --trust            # 普通命令免确认（危险命令仍会问）
```

交互中：`/stats` `/thinking on|off|default` `/reasoning` `/stream` `/help` `/model` `/profile` `/trust` `/v` `/new` `/save` `/exit`；
Ctrl+C 在工具执行中 = 取消该次执行，在提示符下 = 退出。

## 结构

```
mini-agent/
├── agent/
│   ├── config.py   # profile 加载（密钥只走环境变量）
│   ├── metrics.py  # 缓存、推理与用量统计
│   ├── model.py    # OpenAI 兼容 API 的裸 HTTP 客户端
│   ├── tools.py    # Tool 基类 + bash / read / write
│   ├── policy.py   # 安全策略：allow / ask / deny 三档闸门
│   ├── session.py  # JSONL 持久化 + 断点恢复
│   └── loop.py     # Agent 主循环（心脏）
├── evals/          # 题库、隔离运行、判分、比较、轨迹复核
├── main.py         # CLI REPL（组装 + 交互）
└── sessions/       # 会话记录（运行时生成）
```

## 设计决策（轻量 ADR）

| # | 决策 | 备选方案 | 为什么 |
|---|------|----------|--------|
| 1 | 工具错误作为观察值返回，不抛异常 | fail-fast 崩溃 | agent 的价值就在自纠错；模型看到报错会自己改 |
| 2 | 裸 httpx 调 API，不用 openai SDK | 用 SDK | 学习目的：亲手处理 tool_calls 协议、重试、错误码 |
| 3 | 默认流式，允许关闭 | 整包等待 | 尽早显示内容，工具在确认整轮完整后才执行 |
| 4 | 工具输出截断（砍中间留头尾），历史不总结 | 上下文总结压缩 | 总结引入第二次模型调用和新失败模式；截断免费且够用 |
| 5 | JSONL 保存对话与事件 | 记录每个网络包 | 便于恢复和排查，动态提示和裁剪在请求时生成 |
| 6 | 确认是循环层统一闸门，不是工具各自实现 | 每个工具自查 | 安全逻辑集中一处，加工具不会漏 |
| 7 | 三档策略 + /trust 开关 | 纯黑名单 / 全部询问 | 黑名单会被绕过（太松），全问吵得没法用（太紧） |
| 8 | 崩溃恢复：孤儿 tool_call 补合成结果 | 丢弃损坏会话 | 10 行代码处理 90% 的崩溃场景 |
| 9 | 重复检测：连续相同调用注入点醒消息 | 直接终止 | 比终止温和，给模型一次自救机会 |
| 10 | ui/confirm 用依赖注入（鸭子类型） | 循环里直接 print | 循环对传输方式无知，以后换 Web UI 零改动 |

**诚实的安全边界**：policy.py 的静态模式匹配定位是「防模型手滑」，不是「防恶意」——`python -c`、编码命令都能绕过黑名单。真正的隔离靠沙箱（docker / 只读挂载 / seccomp），见 roadmap。

## 后续计划

见[版本路线](docs/roadmap.md)。交互会话和实验输出均可能包含文本与文件内容，请勿公开上传。

## 依赖

- Python 3.11+（低版本需 `pip install tomli`）
- httpx（唯一第三方库）
