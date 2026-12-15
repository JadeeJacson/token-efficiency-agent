# 11 · directory

检查跨文件查找和结果保留形式。

[查看源题](../../../lab/paired.py) · [查看判分](../../../lab/cases.py)

```powershell
python -m evals.lessons
Get-Content -Encoding UTF8 eval-runs/local/lessons/03_paired/11_directory.json
python -m lab.run --offline --study search --group directory --seeds 1 --out eval-runs/local/directory
```

只验证机制，使用新输出目录避免覆盖。
