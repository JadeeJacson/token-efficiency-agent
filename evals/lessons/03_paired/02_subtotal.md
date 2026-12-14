# 2 · subtotal

核对金额合计，留意压缩是否漏掉原始证据。

[查看源题](../../../lab/paired.py) · [查看判分](../../../lab/cases.py)

```powershell
python -m evals.lessons
Get-Content -Encoding UTF8 eval-runs/local/lessons/03_paired/02_subtotal.json
python -m lab.run --offline --study context --group subtotal --seeds 1 --out eval-runs/local/subtotal
```

只验证机制，使用新输出目录避免覆盖。
