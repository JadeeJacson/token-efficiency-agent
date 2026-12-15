# 19 · stock

从期初库存推算期末库存，排除作废变动。

[查看源题](../../../lab/paired.py) · [查看判分](../../../lab/cases.py)

```powershell
python -m evals.lessons
Get-Content -Encoding UTF8 eval-runs/local/lessons/03_paired/19_stock.json
python -m lab.run --offline --study workflow --group stock --seeds 1 --out eval-runs/local/stock
```

只验证机制，使用新输出目录避免覆盖。
