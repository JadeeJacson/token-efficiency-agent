# Control Code

交互终端与评测共用 Agent 循环。下图从 119 列的终端记录生成，使用本地模拟模型和示例用量。

![Control Code 琥珀主题](assets/control-code.svg)

[运行时与策略接口](runtime-architecture.md) · [Scope 概念图](assets/cc-scope.webp)

## 快速上手

尚未下载仓库或安装依赖时，先按[下载与安装步骤](../README.md#下载与试用-control-code)准备 Git、Python 3.11+ 和虚拟环境。以下命令在仓库根目录执行；Windows 也可使用首页的 `.venv\Scripts\python.exe`，不必修改 PowerShell 执行策略。

在仓库根目录安装依赖后启动。首次全屏启动会打开服务配置表单，填写名称、OpenAI 兼容 API 地址、模型 ID 和 API Key；用 Tab 切换输入框和按钮，在复选框上按空格切换。保存后立即进入对话，服务地址和模型保存在本地 `config.toml.providers.json`，不会覆盖原有 `config.toml`。Windows 上可勾选“记住 API Key”，使用当前用户、本机的系统凭据管理器保存，重启后自动读取；不勾选时本次输入不会持久保存。已有环境变量配置仍可使用，其他平台暂只支持环境变量或本次输入。

已保存的密钥绑定服务名称和 API 地址；修改地址不会自动沿用原密钥。在 `/setup` 中可替换或删除已保存的密钥，删除不影响当前已加载的会话或环境变量；取消勾选不会删除以前保存的密钥。读取顺序为本次输入、环境变量、系统凭据、旧配置中的密钥。若系统凭据库不可用，可取消勾选以临时使用，程序不会自动改为明文保存。密钥不会写入服务配置，但同一 Windows 用户下运行的程序可能访问该用户的系统凭据。

在 TUI 输入 `/setup` 可添加或修改服务，输入 `/profile` 列出服务、`/profile 名称` 切换服务，`/model 模型ID` 切换模型。填写地址和密钥后用 Tab 离开密钥框，程序会向所填地址的 `/models` 发送请求并携带密钥；模型框按 ↑ / ↓ 可选择，获取失败也可手动输入。只有服务在模型列表中明确返回支持的思考档位时才展示可选项，否则留空使用服务默认或根据服务商文档手动输入。服务必须兼容 OpenAI Chat Completions 并支持工具调用；不同服务对流式用量、思考等可选参数的支持可能不同。非交互模式仍可使用 [config.example.toml](../config.example.toml) 和环境变量。

```powershell
python -m pip install -r requirements.txt
python main.py --tea
```

输入 `/status`，看到 `agent        control-tea` 即已启用。要在其他项目里试用，启动时加 `--cwd "项目目录"`。先试一个只读任务，例如“分别读取 README.md 和 requirements.txt，说明如何运行离线演示，不修改文件”。用 `/trace` 查看工具调用，`/cache` 查看服务返回的缓存记录。

### 遇到问题

- **没有出现全屏界面**：在交互式终端中直接启动，不要传 `--plain`；重定向输入输出或设置 `TERM=dumb` 时程序会使用普通滚动模式。
- **模型列表获取失败**：检查地址、密钥和网络，然后手动填写模型 ID。部分兼容服务的 `/models` 不可用，但可能仍支持对话接口。
- **首条消息报认证或模型错误**：保存配置本身不验证模型请求。通过 `/setup` 检查服务商提供的 API 基地址、密钥和模型 ID，并确认服务支持工具调用。
- **重启后要求重新输入密钥**：在 Windows 的配置表单中勾选“记住 API Key”；系统凭据库不可用时可本次临时使用。其他平台可通过 `config.toml` 的 `api_key_env` 配置环境变量。

请求内容和工具读取的内容会发送给所选模型服务，可能产生服务费用。默认允许读取和创建新文件，覆盖、编辑和命令执行等操作需要确认；审批不是操作系统级沙箱。

### 选择运行策略

| 启动命令 | 生效范围 |
|---|---|
| `python main.py` | 默认 Control，保留原有交互行为 |
| `python main.py --candidate` | 第一轮候选，含长文件预览与回查、写前版本检查、稳定请求编号和历史前缀 |
| `python main.py --tea` | 在候选上启用 [RC1 的直接补读](controlcode/round1-release.md)、[独立小读取合批提示与写后字节核对](adr/40-tea-write-receipts.md) |

`--tea` 用于交互式 Control Code，全屏与 `--plain` 均支持。它与 `--candidate` 二选一，不适用于 `--agent mini`。策略不随界面设置保存，恢复最近会话用 `python main.py --tea --resume`。模型、推理档位、项目记忆、命令审批和工作目录仍由原配置或参数决定。横评使用独立的隔离环境和预算。

- **读取**　提示模型将 2 到 4 个路径已知、互不依赖的小读取放在同一回复中。模型决定是否合批，每项仍单独检查权限并执行。
- **写入**　已有文件需在当前轮先读取。版本冲突需要重新读取。写入后仅在策略允许读取时核对字节，回执只确认当时的落盘内容。仍需检查派生文件、业务字段和测试结果。
- **首个任务的交付核验**　可用 `python main.py --tea --require-read decision.txt` 启动，第一条消息输入“先读取 decision.txt。概括当前决定。”当声明的来源、首句和权限相符且缺少有效回执时，默认最多直接补读一批。可用 `--verification remind` 先提醒，或用 `--verification off` 关闭补读。未声明来源时不会自动追加这类读取。可用 `--require-json deploy.json enabled true` 核验指定字段，核验目标不授予写权限。

### 界面偏好

按 F1 查看快捷键。按 F2，使用上下键定位、空格选取观测项，最后再按 F2 应用。输入 `/settings save` 将主题、显示预设、工具和思考详略、用量模式以及观测项保存至本机的 `sessions/control-code.json`。不包含服务配置、密钥或权限。命令行指定的选项优先。启动参数 `--ui` 会重新应用整套预设，再应用单项参数。

| 主题 | 色彩 |
|---|---|
| amber | 琥珀、蜂蜜色，默认 |
| forest | 森林底色、抹茶绿 |
| pink | 莓果底色、樱花粉 |
| silver | 浅灰底色、石墨灰 |
| hacker | 近黑底色、荧光绿 |

`/theme forest` 立即切换。终端的调色板会影响显示效果。设置 NO_COLOR 可关闭颜色。重定向或非交互式输入输出自动使用滚动模式，也可显式传入 `--plain`。此模式支持斜杠命令，保留历史滚动，不接管全屏、补全或系统剪贴板。

## 视图与快捷键

| 操作 | 用法 |
|---|---|
| 命令与输入 | 空输入按 Ctrl+P 或输入 / 打开菜单，Tab 补全，Enter 采纳选项后再按一次发送，Alt+Enter 换行 |
| 编辑 | 上下键回顾输入，Ctrl+R 搜索历史，@ 补全工作区路径，仅插入路径文字 |
| 浏览 | 鼠标滚轮或 PgUp / PgDn 浏览对话，Ctrl+O 切换工具详略，Ctrl+T 切换思考显示，Ctrl+L 清屏 |
| 单条详情 | F5 / F6 选择思考或工具块，F7 展开或折叠；F8 返回最新内容 |
| 确认 | 仅 y 或 Y 允许，Enter、n 或 Esc 拒绝。覆盖工作区内的小型 UTF-8 文件时可预览部分差异 |
| 停止 | Ctrl+C 清空输入或取消当前任务。等待确认时 Ctrl+C 会拒绝并取消任务。空输入按 Ctrl+D 退出 |
| 本地会话 | /sessions 列表，/sessions 1 恢复，/new 新建，/save 显示路径，/copy 复制最后回答，/export 导出对话与工具返回 |

助手、思考、工具调用和确认各自分块；成功工具默认折叠，失败、拒绝和中断默认展开。上翻查看历史时，新输出不会强制跳回底部。取消是协作式的。已进入阻塞调用的网络请求或工具可能要等返回或超时。取消后剩余工具会补齐未执行的结果，保持历史可恢复。取消不会撤销已经发生的写入。会话和导出文件可能包含敏感信息，分享前请检查。

| 模式 | 默认展示 |
|---|---|
| /ui normal | 精简用量、折叠思考、工具摘要 |
| /ui learn | 详细用量、展开思考和工具 |
| /ui eval | 详细用量、折叠思考和工具、任务结束展示轨迹 |

单独调整用量行可使用 `/usage compact`、`/usage detail`、`/usage off`。/v 调整工具输出，/last 查看最近一次工具交给模型的文本，已经被工具截断的部分无法恢复。/reasoning 只控制显示。服务端未返回的思考内容无法显示，思考片段不会写入对话日志。

## 观测区

按 F3 收起右栏，再按一次恢复。默认折叠到输入框上方的一行。用 F2 选择指标，F4 将首项移到末尾，便于查看放不下的项目。F4 只临时轮换，保存顺序使用 /statusline。折叠和移动面板会保留已选指标。

| 命令 | 布局 |
|---|---|
| /panel auto | 满 106 列显示 32 列右栏，更窄时使用底栏 |
| /panel bottom | 输入框上方单行显示，作为 F3 的折叠位置 |
| /panel rail | 16 列窄右栏，作为 F3 的折叠位置。终端不足 90 列时临时退到底栏 |
| /panel off | 暂时隐藏观测区，/panel auto 恢复。/statusline off 则清空字段选择 |

[查看底栏效果](assets/control-code-bottom.svg) · [查看窄右栏效果](assets/control-code-rail.svg)

可以用 `--panel rail` 启动，或用 `/settings save` 保存当前布局和折叠偏好。普通滚动模式只区分展示与隐藏。可逐项指定观测顺序。

```text
/statusline context cache session_cache cost latency first tools total
/statusline off
/settings save
```

| 字段 | 口径 |
|---|---|
| context | 上次请求的 prompt_tokens 与模型窗口之比，包含缓存命中量。未收到用量时留空 |
| budget、cuts | 组装请求后，裁剪后的 JSON 消息字符数和省略的历史工具结果数。120,000 字符是尝试裁剪的阈值，工具定义另计 |
| input、output、reasoning | 最近一次模型请求用量。推理量是输出的细分项 |
| session_cache、cost | 会话累计命中量除以累计输入量。按每次请求当时的 profile 单价加总费用，切换模型后既往费用保持不变。有请求缺少计量或价格时，累计费用显示为 — |
| cache、miss | 命中 Token 占输入的比例，以及未命中的输入量。相邻已知命中率下降至少 40 个百分点时提示，原因需另查 |
| latency、first、retries | 请求耗时、首个增量延迟、重试次数，含服务等待。首段可能是思考或工具片段 |
| tools、errors、turns、time | 最近任务的工具数、未成功工具数（含拒绝与取消）、请求轮次、任务结束后的总耗时。工具计时包含确认等待 |
| total | 本次打开会话以来累计用量。恢复会话后重新计数 |

`/usage` 展示上次请求、当前任务和打开以来的统计，/stats 显示累计用量。/cache 按请求查看命中记录，累计用总命中数除以总输入数。缺失值不补零。/context 展示分角色的字符占比和单列的工具定义。/trace 展示模型、策略、确认、工具及终态记录。

## 模型和参数

`/model 名称` 在当前服务下改模型名，补全列表来自本地配置，不保证当前端点提供所有候选模型。使用 `/profile 名称` 重新加载指定服务、模型与请求参数。切换服务后继续对话会将当前历史发给新服务。/config 和 /status 仅显示允许公开的配置字段。

`/effort low` 设置下一次请求的 reasoning_effort。可用 default、none、minimal、low、medium、high、xhigh、max。default 不发送该字段。/thinking on、off、default 控制 enable_thinking。具体支持范围取决于服务。/stream 切换流式传输。

窗口大小只影响显示。可以用 `--context-window 1000000` 覆盖初始值，或按 config.example.toml 的 context_windows 表逐模型配置。也可在对应 profile 下写 context_window。未配置时不推测窗口大小；请按实际端点填写。切换模型或 profile 后重新查表。

## Windows 命令确认

在 Windows 交互模式下，工具继续使用 bash 这个协议名。Python 的 shell=True 通过系统命令解释器执行命令，默认通常为 cmd.exe。启动终端是 PowerShell 并不意味着 Agent 工具也使用 PowerShell。模型会收到 Windows 语法提示。

默认所有 shell 命令都确认。开启 /trust 后，CMD 的 del、erase、rd、rmdir，PowerShell 的 Remove-Item、ri，以及若干覆盖、移动与系统操作仍会请求确认。匹配忽略大小写，检查复合命令，确认提示和拦截使用同一规则。静态规则可能误报或漏报，不能替代系统隔离。请只在专用工作目录中使用，保留默认确认。

参考 [Python subprocess](https://docs.python.org/3/library/subprocess.html#subprocess.Popen)、[Microsoft del](https://learn.microsoft.com/windows-server/administration/windows-commands/del)、[Microsoft rmdir](https://learn.microsoft.com/windows-server/administration/windows-commands/rmdir) 和 [PowerShell Remove-Item](https://learn.microsoft.com/powershell/module/microsoft.powershell.management/remove-item)。

## GUI 接入

`control` 不导入 Rich 或 prompt_toolkit。宿主负责输入、渲染、确认、线程调度和剪贴板。用下列方式连接已有的 agent、profile 和 cfg。

```python
from pathlib import Path
from queue import SimpleQueue

from control.commands import Controller
from control.state import Monitor, Settings

events = SimpleQueue()


def emit(kind, text, **meta):
    events.put((kind, text, meta))


prefs = agent.session.dir / "control-code.json"
monitor = Monitor(emit, Settings.load(prefs))
agent.ui = monitor
agent.model.on_delta = monitor.delta
# 由宿主提供 confirm 回调，在 GUI 主线程展示确认，由工作线程等待布尔结果。
agent.ctx.confirm = confirm
controller = Controller(agent, profile, cfg, Path("config.toml"), prefs)
controller.switch(agent.session)
controller.execute("/effort low")
status = controller.status()
stats = monitor.snapshot()
```

在单个工作线程调用 agent.run，主线程消费事件并刷新视图。kind 包括 turn、reasoning、content、finish、tool、result、diff、ask、usage、info、warn。finish 表示该次模型流结束。usage 在相应工具组结束后发出。原始片段可能包含控制字符，宿主须清洗后再显示。monitor.trace 提供最近任务的结构化事件。执行中避免切换模型、配置或会话。可设置 monitor.cancel 请求取消，处理未决确认，下一次运行前调用 monitor.cancel.clear()。退出时关闭 agent.model.http。

controller.execute 返回带 text 和 action 的 Response。mascot 动作的 text 指定预览效果。宿主处理 session、copy、clear、exit 等动作，并处理配置或文件错误。界面宿主不得直接将未经用户确认的模型输出解释成控制命令。
