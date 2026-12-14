# 从第一道题开始

编号按首次提交的阶段排列，同一提交内按建议阅读顺序。阅读题目时先看 prompt，手推工具路径，再看真值，最后对照判分器。编号仅用于导航，历史题号和划分不变。

| 顺序 | 首次提交 | 题目 | 阅读目标 |
|---|---|---|---|
| 01 | 612b191 | [核心题](01_core) | 40 题，先看 direct-1、lookup-1、transform-1。records 由 [load_cases](../tasks.py) 展开 |
| 02 | 76b1b2f | [机制探针](02_probes) | 13 个模板，各取种子 0，先看 patch 和 recall |
| 03 | dc0f9b6 | [配对实验](03_paired) | 19 个模板，先看同一对题的 clean 和 stress，再看四组配置 |
| 04 | e697a8e | [模型难题](04_models) | 3 种台账任务，把单轮决策和多轮工具执行分开 |

01、02 是只读样例，03、04 是按题组的导读。执行下列命令可在本地生成四章全部输入、预期结果及配对题两侧，默认每个生成器取一个种子。正式执行仍使用原始题库和生成器。

```powershell
python -m evals.lessons
python -m evals.run --offline --out eval-runs/local/first
python -m evals.review eval-runs/local/first --id transform-1 --regrade
```

回归测试从 [tests](../../tests) 的 test_01 开始，依次覆盖模型参数、流式协议、终态判分、模块实验、配对实验、模型对照、交互界面和 Windows 策略。参考 [版本与产物](../../docs/v03.md)。
