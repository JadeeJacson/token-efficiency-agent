# 06 · 恢复跨阶段的文件状态

先看 D1，再看同一种子的 D4。把初始状态、后续改动和仍需恢复的旧信息分开记录。

对照摘要和带引用摘要。检查原文取回能否补齐旧信息，同时保留最新版本。

[生成器](../../../lab/v2.py) · [判分](../../../lab/cases.py) · [策略](../../../lab/policies.py)

```powershell
python -m evals.lessons
Get-Content -Raw -Encoding UTF8 eval-runs/local/lessons/06_v2/06_file-state-recovery.json | ConvertFrom-Json | Select-Object id,difficulty,prompt,stages
python -m lab.run --suite v2 --group file-state-recovery --seeds 1 --matrix lab/v2.toml --only context-full summary summary-ref
```

最后一条命令仅预览实验配置。
