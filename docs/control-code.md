# Control Code

交互终端与评测共用 Agent 循环。下图从 119 列的终端记录生成，使用本地模拟模型和示例用量。

![Control Code 琥珀主题](assets/control-code.svg)

[运行时与策略接口](runtime-architecture.md) · [Scope 概念图](assets/cc-scope.webp)

## 快速上手

在 Windows Terminal 中安装依赖并使用已有配置启动。没有配置时，先按 README 复制示例并设置对应的密钥环境变量。

```powershell
python -m pip install -r requirements.txt
python main.py --theme amber --ui normal
```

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
| 浏览 | PgUp 和 PgDn 翻页，Ctrl+O 切换工具详略，Ctrl+T 切换思考显示，Ctrl+L 清屏 |
| 确认 | 仅 y 或 Y 允许，Enter、n 或 Esc 拒绝。覆盖工作区内的小型 UTF-8 文件时可预览部分差异 |
| 停止 | Ctrl+C 清空输入或取消当前任务。等待确认时 Ctrl+C 会拒绝并取消任务。空输入按 Ctrl+D 退出 |
| 本地会话 | /sessions 列表，/sessions 1 恢复，/new 新建，/save 显示路径，/copy 复制最后回答，/export 导出对话与工具返回 |

取消是协作式的。已进入阻塞调用的网络请求或工具可能要等返回或超时。取消后剩余工具会补齐未执行的结果，保持历史可恢复。取消不会撤销已经发生的写入。会话和导出文件可能包含敏感信息，分享前请检查。长粘贴仅折叠显示，实际发送完整输入。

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

窗口大小只影响显示。可以用 `--context-window 1000000` 覆盖初始值，或按 config.example.toml 的 context_windows 表逐模型配置。也可在对应 profile 下写 context_window。兼容旧配置时，项目常用的 qwen3.8-flash 和 qwen3.8-max 暂按 1,000,000 显示，其他未知窗口不推测。请按你的实际端点调整。切换模型或 profile 后重新查表。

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
