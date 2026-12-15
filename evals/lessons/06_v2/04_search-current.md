# 04 · 辨认当前定义和调用方

先看 D1，再看同一种子的 D4。区分新旧名称、定义位置与生产调用文件。按文件去重。

对照预览引用和可搜索引用两组，检查 search_calls、search_hits 与实际取回内容。

[生成器](../../../lab/v2.py) · [判分](../../../lab/cases.py) · [策略](../../../lab/policies.py)

```powershell
python -m evals.lessons
Get-Content -Raw -Encoding UTF8 eval-runs/local/lessons/06_v2/04_search-current.json | ConvertFrom-Json | Select-Object id,difficulty,prompt,stages
python -m lab.run --suite v2 --group search-current --seeds 1 --matrix lab/v2.toml --only result-full preview-ref preview-ref-search
```

最后一条命令仅预览实验配置。
