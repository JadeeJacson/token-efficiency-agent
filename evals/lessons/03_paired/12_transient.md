# 12 · transient

对照瞬时失败前后的重试次数。

[查看源题](../../../lab/paired.py) · [查看判分](../../../lab/cases.py)

```powershell
python -m evals.lessons
Get-Content -Encoding UTF8 eval-runs/local/lessons/03_paired/12_transient.json
python -m lab.run --offline --study recovery --group transient --seeds 1 --out eval-runs/local/transient
```

只验证机制，使用新输出目录避免覆盖。
