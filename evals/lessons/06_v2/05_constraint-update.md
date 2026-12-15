# 05 · 在多个阶段跟踪需求变更

先看 D1，再看同一种子的 D4。按 stages 顺序列出当前有效的发布参数。每次更新后标记哪些旧值已经失效。

检查 stage、summary 和写文件事件的顺序。把摘要调用的 token 算入总成本，再看最终文件有无使用过期值。

[生成器](../../../lab/v2.py) · [判分](../../../lab/cases.py) · [策略](../../../lab/policies.py)

```powershell
python -m evals.lessons
Get-Content -Raw -Encoding UTF8 eval-runs/local/lessons/06_v2/05_constraint-update.json | ConvertFrom-Json | Select-Object id,difficulty,prompt,stages
python -m lab.run --suite v2 --group constraint-update --seeds 1 --matrix lab/v2.toml --only context-full summary summary-ref
```

最后一条命令仅预览实验配置。
