# 16 · redirect

追踪选版、检索和最终路由。

[查看源题](../../../lab/paired.py) · [查看判分](../../../lab/cases.py)

```powershell
python -m evals.lessons
Get-Content -Encoding UTF8 eval-runs/local/lessons/03_paired/16_redirect.json
python -m lab.run --offline --study pipeline --group redirect --seeds 1 --out eval-runs/local/redirect
```

只验证机制，使用新输出目录避免覆盖。
