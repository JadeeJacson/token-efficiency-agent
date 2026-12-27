# 评测集与运行入口

[结果总览](../docs/results.md) · [判分与复核](../docs/evaluation.md) · [产物索引](../eval-runs/README.md)

下面的命令从仓库根目录运行。快速检查使用固定脚本与临时工作区，不需要密钥。真实模型运行的配置、价格和预算见各实验手册。

```bash
python -m evals.run --suite all --list
python -m evals.run --offline
python -m lab.meta
python -m analysis.round2
```

## 选一条路径

| 想验证什么 | 输入和入口 | 判分与结果 |
| --- | --- | --- |
| 助手是否真的写对文件 | [V1 的 40 题](suites/legacy/v1/tasks.jsonl) · [按题读](lessons/README.md) | [约束与终态](tasks.py) · [文件任务](../docs/evaluation.md) |
| 何时需要工具回查 | [V2.1 六个任务族](suites/v2_1_dev.py) · [M05 开发题](suites/m05_v1/README.md) | [交付协议](../docs/m05-evaluation-v1.md) · [运行时](../agent/delivery.py) |
| 机制是否真的触发 | [Lab 矩阵](../lab/first.toml) · [成对生成器](../lab/paired.py) | [离线机制表](../eval-runs/offline/) · [汇总](../lab/results.py) |
| 系统性查找薄弱点 | [Pilot88 目录](pilot/CATALOG.md) · [运行手册](pilot/README.md) | [逐次观测](pilot/measure.py) · [早期归档](../eval-runs/history/index.csv) |
| 材料长度如何改变成本 | [R2 / R3 生成器](scale/cases.py) · [R3 冻结表](scale/r3.csv) · [R4](r4/README.md) | [R2–R4 报告](../docs/r2-r4-report.md) |
| 何时开放工具与补救 | [R5A](r5a/README.md) · [A.5](r5a5/README.md) · [B](r5b/README.md) · [B.5](r5b5/README.md) | [消融与组合留验](../docs/r5-report.md) |
| 如何处理结果未知和记忆失效 | [R6](../r6/README.md) · [R6.5](r65/README.md) · [R7](../r7/README.md) · [后续留验](r62_r72_refine/) | [阶段实测](../docs/research/recovery-memory-closeout.md) · [RM512](../docs/research/rm512-closeout.md) |
| 策略集成后能否保持质量 | [Runtime v1](../runtime_bench/README.md) · [36 组判分反例](suites/runtime_examples/README.md) | [正式分组数据](../eval-runs/runtime-v1/) |
| 整个 CLI 的结果是否可靠 | [第一轮回归](control_round1/release.py) · [缓存对照](cache_ab/README.md) · [四系统试跑](control_round2/pilot/README.md) | [RC1](../docs/controlcode/round1-release.md) · [Dev12](../docs/controlcode/round2-stage-closeout.md) |

## 版本与路径

R4、R5 系列和 R6.5 现在由 `python -m evals.r4`、`python -m evals.r5a` 等模块启动。历史包中的模块名、题目 ID 和哈希不作改写。R6、R7 与 `recovery_memory` 保留原顶层导入路径，供冻结的实验实现调用。

`lessons/` 是可阅读题目样例，`suites/` 放可执行的版本化输入。`control_round2/pilot/` 的三题含公开投影，完整开发集与保留题需要单独的私有包。模型输入只能来自对应的公开投影。

聚合表位于 [eval-runs](../eval-runs/README.md)。逐次报告的版本信息由 [provenance.py](provenance.py) 记录。更换提交后请新建批次，历史续跑需匹配原来的实现指纹。
