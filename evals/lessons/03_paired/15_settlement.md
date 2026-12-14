# 15 · settlement

检查最新合约与跨行条款对结算结果的影响。

[查看源题](../../../lab/paired.py) · [查看判分](../../../lab/cases.py)

```powershell
python -m evals.lessons
Get-Content -Encoding UTF8 eval-runs/local/lessons/03_paired/15_settlement.json
python -m lab.run --offline --study pipeline --group settlement --seeds 1 --out eval-runs/local/settlement
```

只验证机制，使用新输出目录避免覆盖。
