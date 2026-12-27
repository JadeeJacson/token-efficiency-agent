# 维护与复核

从仓库根目录使用 Python 3.11 或更高版本。项目测试需要 `requirements.txt` 和 `pytest`。以下检查不请求在线模型。

```bash
python -m analysis.check_docs
python -m analysis.demo
python -m pytest -q
python -m lab.meta
python -m evals.suites.runtime_examples.check
python -m analysis.history
python -m analysis.r4_baseline
python -m analysis.r5_results
python -m analysis.rm512_closeout
python -m analysis.round2
```

Windows 在 Python 3.12、3.13 上执行必过回归，3.11 为观察项。Linux 使用 Python 3.12 并重新生成[首页图表](research-index.md)。离线测试覆盖公开预览、计量和请求转发。真实四方运行需要 Linux、Bubblewrap 和额外环境，见[运行器说明](../evals/control_round2/pilot/README.md)。

pytest 默认使用同一个临时目录。需要并行启动多次回归时，每次传入独立、可清空的 `--basetemp` 目录。

## 代码边界

| 范围 | 维护约定 |
| --- | --- |
| [agent](../agent/) | 模型与工具协议、会话、策略。不得引入题目真值、私有清单或判分依赖 |
| [control](../control/) · [ui](../ui/) | 交互宿主、无界面适配与展示。确认、取消和日志持久化独立于展示回调 |
| [evals](../evals/README.md) · [lab](../lab/) | 任务生成、隔离工作区、机制对照和判分 |
| [analysis](../analysis/) · [eval-runs](../eval-runs/) | 只读证据复算与分批保存。保留判分版本、批次和原始分数 |
| [tests](../tests/) | 按 runtime、evaluation、experiments、controlcode 分组。默认还收集计量和 Runtime 自检 |

编写代码时用能说明角色、单位或生命周期的名字。把注释放在失败恢复、权限变化、分母选择和版本失效等关键处。格式约定位于 [ruff.toml](../ruff.toml)。安装 Ruff 后使用 `ruff format --check .` 核对。

## 冻结源码与字段

- `control/headless.py`、`runtime_bench/ledger.py` 和 `evals/control_round2/selfset_core.py` 被已分发的运行包或判分器按内容摘要校验。
- `recovery_memory/*.py` 与 `recovery_memory/setting_retest/*.py` 分别对应两次历史实现。后续实验的回归测试直接验证它们的源码指纹。这两个目录下的旧标识符保持不变。
- `evals.scale.cases.Spec.k` 由 `asdict` 直接写入评测清单，表示 1024 个单位的规模档。它是存储字段。`_` 仅表示忽略返回值。
- 需要调整冻结实现时应新建版本，并给新旧版本分别保留证据。不要通过更新历史哈希使测试通过。脚本和新实验的实现指纹会随源码变化，旧实验的断点续跑应检出相应的旧提交。

## 目录迁移

旧命令 `python -m r4`、`python -m r5a`、`python -m r5a5`、`python -m r5b`、`python -m r5b5`、`python -m r65` 增加 `evals.` 前缀。R6、R7 保留原模块路径。[Windows 脚本](../scripts/)从仓库根目录移入 `scripts/`。原 `docs/controlcode/evidence` 与 `docs/research/evidence` 分别移至 `eval-runs/controlcode` 和 `eval-runs/recovery-memory`。

[历史索引](../eval-runs/history/index.csv)保留早期 44 个批次的文件计数和内容摘要。[归档说明](../eval-runs/README.md)包含完整 Git 历史和离线包两种复核方法。使用新批次名保存后续结果，禁止覆盖已有报告。
