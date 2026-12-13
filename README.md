# mini-agent

一个用于学习的最小 AI agent：模型 + 循环 + 工具 + 上下文管理，~1000 行 Python（一半是讲解注释），零框架。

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

交互中：`/help` `/model` `/profile` `/trust` `/v` `/new` `/save` `/exit`；
Ctrl+C 在工具执行中 = 取消该次执行，在提示符下 = 退出。

## 结构

```
mini-agent/
├── agent/
│   ├── config.py   # profile 加载（密钥只走环境变量）
│   ├── model.py    # OpenAI 兼容 API 的裸 HTTP 客户端
│   ├── tools.py    # Tool 基类 + bash / read / write
│   ├── policy.py   # 安全策略：allow / ask / deny 三档闸门
│   ├── session.py  # JSONL 持久化 + 断点恢复
│   └── loop.py     # Agent 主循环（心脏）
├── main.py         # CLI REPL（组装 + 交互）
└── sessions/       # 会话记录（运行时生成）
```

## 设计决策（轻量 ADR）

| # | 决策 | 备选方案 | 为什么 |
|---|------|----------|--------|
| 1 | 工具错误作为观察值返回，不抛异常 | fail-fast 崩溃 | agent 的价值就在自纠错；模型看到报错会自己改 |
| 2 | 裸 httpx 调 API，不用 openai SDK | 用 SDK | 学习目的：亲手处理 tool_calls 协议、重试、错误码 |
| 3 | v1 不做流式输出 | 一开始就做 | 流式 tool_calls 分片合并易错，且只改善体验不改善功能 |
| 4 | 工具输出截断（砍中间留头尾），历史不总结 | 上下文总结压缩 | 总结引入第二次模型调用和新失败模式；截断免费且够用 |
| 5 | JSONL 存「模型看到的」而非「原始发生的」 | 存全量原文 | JSONL 的使命是可复现：重载 = 精确重建请求上下文 |
| 6 | 确认是循环层统一闸门，不是工具各自实现 | 每个工具自查 | 安全逻辑集中一处，加工具不会漏 |
| 7 | 三档策略 + /trust 开关 | 纯黑名单 / 全部询问 | 黑名单会被绕过（太松），全问吵得没法用（太紧） |
| 8 | 崩溃恢复：孤儿 tool_call 补合成结果 | 丢弃损坏会话 | 10 行代码处理 90% 的崩溃场景 |
| 9 | 重复检测：连续相同调用注入点醒消息 | 直接终止 | 比终止温和，给模型一次自救机会 |
| 10 | ui/confirm 用依赖注入（鸭子类型） | 循环里直接 print | 循环对传输方式无知，以后换 Web UI 零改动 |

**诚实的安全边界**：policy.py 的静态模式匹配定位是「防模型手滑」，不是「防恶意」——`python -c`、编码命令都能绕过黑名单。真正的隔离靠沙箱（docker / 只读挂载 / seccomp），见 roadmap。

## Roadmap

1. 流式输出（含 tool_calls 分片合并）
2. 第二个 provider 实现（Anthropic 原生协议），验证 ModelClient 抽象
3. edit 工具（字符串替换），替代「读全文再覆盖写」
4. 上下文总结压缩（历史超长时的完整方案）
5. MCP 工具接入（把工具注册表换成动态发现）
6. 沙箱执行（docker 跑 bash，policy 降级为第二道防线）
7. eval：一组固定任务 + 通过率，改提示词/模型后跑分对比

## 依赖

- Python 3.11+（低版本需 `pip install tomli`）
- httpx（唯一第三方库）
