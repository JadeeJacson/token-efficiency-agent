# 从第一道题开始

编号按首次提交的阶段排列，同一提交内按建议阅读顺序。阅读题目时先看 prompt，手推工具路径，再看真值，最后对照判分器。编号仅用于导航，历史题号和划分不变。

| 顺序 | 首次提交 | 题目 | 阅读目标 |
|---|---|---|---|
| 01 | 612b191 | [核心题](01_core) | 40 题，先看 direct-1、lookup-1、transform-1。records 由 [load_cases](../tasks.py) 展开 |
| 02 | 76b1b2f | [机制探针](02_probes) | 13 个模板，各取种子 0，先看 patch 和 recall |
| 03 | dc0f9b6 | [配对实验](03_paired) | 19 个模板，先看同一对题的 clean 和 stress，再看四组配置 |
| 04 | e697a8e | [模型难题](04_models) | 3 种台账任务，把单轮决策和多轮工具执行分开 |
| 05 | 2669507 | [桥接回归](05_bridge/01_regression.md) | 沿用 9 道旧题，检查基础能力有无退化 |
| 06 | 2669507、0e3a4c8 | [产品策略 v2.1-dev](06_v2) | 6 个任务族。先看 D1，再对照加难后的 D2–D4 |

01、02 是只读样例，03 至 06 是按题组的导读。执行下列命令可在本地生成六章全部输入、预期结果及配对题两侧，默认每个生成器取一个种子。正式执行仍使用原始题库和生成器。

```powershell
python -m evals.lessons
python -m evals.run --offline --out eval-runs/local/first
python -m evals.review eval-runs/local/first --id transform-1 --regrade
```

回归测试从 [tests](../../tests) 的 test_01 开始，依次覆盖模型参数、流式协议、终态判分、模块实验、配对实验、模型对照、交互界面和 Windows 策略。test_09 至 test_12 依次检查预设与编号、实验版本、原始产物归档及 v2 策略。参考 [版本与产物](../../docs/runtime-architecture.md)。

## 学到第六章时

先读 [ADR-28](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/docs/adr/28-evaluation-v2.md)。前四族练习工具结果的可见范围和取回，后两族练习跨阶段记忆更新。一次只对照同一模板、难度和种子，固定模型与预算。已有 [v2.0 冒烟](https://github.com/JadeeJacson/token-efficiency-agent/tree/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/eval-runs/v2-dev-smoke-20261215)和 [v2.1 校准](https://github.com/JadeeJacson/token-efficiency-agent/tree/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/eval-runs/v2.1-dev-calibration-seeds2-20261215)使用的题面不同，分开阅读。桥接题也要单列。

每个文件按种子依次列出 D1 至 D4。用 `python -m evals.lessons --seeds 2` 可生成 48 条 v2.1 开发样本。下列预览命令和导出题面均无需密钥。

```powershell
python -m lab.meta --suite bridge v2
python -m evals.run matrix --suite v2 --seeds 1 --matrix lab/v2.toml --only result-full preview-ref --group log-triage
python -m evals.run matrix --suite v2 --seeds 1 --matrix lab/v2.toml --only context-full summary-ref --group constraint-update
```
