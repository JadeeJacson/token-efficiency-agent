# 10 · citation

核对相邻行中的证据以及引用。

[查看源题](../../../lab/paired.py) · [查看判分](../../../lab/cases.py)

```powershell
python -m evals.lessons
Get-Content -Encoding UTF8 eval-runs/local/lessons/03_paired/10_citation.json
python -m lab.run --offline --study search --group citation --seeds 1 --out eval-runs/local/citation
```

只验证机制，使用新输出目录避免覆盖。
