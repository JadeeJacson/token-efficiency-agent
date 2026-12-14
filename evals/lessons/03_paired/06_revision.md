# 6 · revision

检查晚到的旧记录能否覆盖高版本事实。

[查看源题](../../../lab/paired.py) · [查看判分](../../../lab/cases.py)

```powershell
python -m evals.lessons
Get-Content -Encoding UTF8 eval-runs/local/lessons/03_paired/06_revision.json
python -m lab.run --offline --study memory --group revision --seeds 1 --out eval-runs/local/revision
```

只验证机制，使用新输出目录避免覆盖。
