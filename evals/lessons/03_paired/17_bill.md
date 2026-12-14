# 17 · bill

核对有效订单和单价，排除作废记录。

[查看源题](../../../lab/paired.py) · [查看判分](../../../lab/cases.py)

```powershell
python -m evals.lessons
Get-Content -Encoding UTF8 eval-runs/local/lessons/03_paired/17_bill.json
python -m lab.run --offline --study workflow --group bill --seeds 1 --out eval-runs/local/bill
```

只验证机制，使用新输出目录避免覆盖。
