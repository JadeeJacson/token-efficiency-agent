# 9 · locator

检查标记与目标值分行时能否定位。

[查看源题](../../../lab/paired.py) · [查看判分](../../../lab/cases.py)

```powershell
python -m evals.lessons
Get-Content -Encoding UTF8 eval-runs/local/lessons/03_paired/09_locator.json
python -m lab.run --offline --study search --group locator --seeds 1 --out eval-runs/local/locator
```

只验证机制，使用新输出目录避免覆盖。
