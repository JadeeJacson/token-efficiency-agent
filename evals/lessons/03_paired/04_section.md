# 4 · section

定位需要编辑的段落，检查变更单截断后的补读。

[查看源题](../../../lab/paired.py) · [查看判分](../../../lab/cases.py)

```powershell
python -m evals.lessons
Get-Content -Encoding UTF8 eval-runs/local/lessons/03_paired/04_section.json
python -m lab.run --offline --study editing --group section --seeds 1 --out eval-runs/local/section
```

只验证机制，使用新输出目录避免覆盖。
