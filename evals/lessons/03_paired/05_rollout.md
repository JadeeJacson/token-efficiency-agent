# 5 · rollout

核对目标与负责人，检查是否误改同名字段。

[查看源题](../../../lab/paired.py) · [查看判分](../../../lab/cases.py)

```powershell
python -m evals.lessons
Get-Content -Encoding UTF8 eval-runs/local/lessons/03_paired/05_rollout.json
python -m lab.run --offline --study editing --group rollout --seeds 1 --out eval-runs/local/rollout
```

只验证机制，使用新输出目录避免覆盖。
