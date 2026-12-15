# 3 · dispatch

检查路由结果是否保留第一份文件的关键信息。

[查看源题](../../../lab/paired.py) · [查看判分](../../../lab/cases.py)

```powershell
python -m evals.lessons
Get-Content -Encoding UTF8 eval-runs/local/lessons/03_paired/03_dispatch.json
python -m lab.run --offline --study context --group dispatch --seeds 1 --out eval-runs/local/dispatch
```

只验证机制，使用新输出目录避免覆盖。
