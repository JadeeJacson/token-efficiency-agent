# 1 · lookup

先读映射表再查订单，比较无关行放大后的召回。

[查看源题](../../../lab/paired.py) · [查看判分](../../../lab/cases.py)

```powershell
python -m evals.lessons
Get-Content -Encoding UTF8 eval-runs/local/lessons/03_paired/01_lookup.json
python -m lab.run --offline --study context --group lookup --seeds 1 --out eval-runs/local/lookup
```

只验证机制，使用新输出目录避免覆盖。
