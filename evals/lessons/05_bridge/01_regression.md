# 01 · 旧题回归

从 direct-1 和 boundary-3 开始。先核对题号、输入文件和允许的操作，再比较核心入口与实验入口的提示词、工具集和终态检查。两次运行题号相同也要核对上下文。

[选题代码](../../suites/v2_1_dev.py)固定 9 个 ID。它们用于发现回归，单独计算成绩。先执行 `python -m evals.lessons`，然后查看 `eval-runs/local/lessons/05_bridge/01_regression.json`。已有[桥接运行](https://github.com/JadeeJacson/token-efficiency-agent/tree/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/eval-runs/v2-bridge-smoke-20261215)可以对照。
