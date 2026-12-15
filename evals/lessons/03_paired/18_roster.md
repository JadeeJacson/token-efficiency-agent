# 18 · roster

检查名单排序与失效记录过滤。

[查看源题](../../../lab/paired.py) · [查看判分](../../../lab/cases.py)

```powershell
python -m evals.lessons
Get-Content -Encoding UTF8 eval-runs/local/lessons/03_paired/18_roster.json
python -m lab.run --offline --study workflow --group roster --seeds 1 --out eval-runs/local/roster
```

只验证机制，使用新输出目录避免覆盖。
