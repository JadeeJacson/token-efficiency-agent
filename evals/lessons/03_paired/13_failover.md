# 13 · failover

主文件持续失败时观察备用路径。

[查看源题](../../../lab/paired.py) · [查看判分](../../../lab/cases.py)

```powershell
python -m evals.lessons
Get-Content -Encoding UTF8 eval-runs/local/lessons/03_paired/13_failover.json
python -m lab.run --offline --study recovery --group failover --seeds 1 --out eval-runs/local/failover
```

只验证机制，使用新输出目录避免覆盖。
