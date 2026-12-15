# 7 · handoff

检查跨会话交接时是否选中最新版本。

[查看源题](../../../lab/paired.py) · [查看判分](../../../lab/cases.py)

```powershell
python -m evals.lessons
Get-Content -Encoding UTF8 eval-runs/local/lessons/03_paired/07_handoff.json
python -m lab.run --offline --study memory --group handoff --seeds 1 --out eval-runs/local/handoff
```

只验证机制，使用新输出目录避免覆盖。
