# 02 · 判断配置最终生效值

先看 D1，再看同一种子的 D4。按配置优先级写出每次覆盖，划掉已回滚的文件。

对照保留全文和仅保留头尾的轨迹，检查决定优先级的证据是否可见。

[生成器](../../../lab/v2.py) · [判分](../../../lab/cases.py) · [策略](../../../lab/policies.py)

```powershell
python -m evals.lessons
Get-Content -Raw -Encoding UTF8 eval-runs/local/lessons/06_v2/02_config-lookup.json | ConvertFrom-Json | Select-Object id,difficulty,prompt,stages
python -m lab.run --suite v2 --group config-lookup --seeds 1 --matrix lab/v2.toml --only result-full preview-ref preview-ref-search
```

最后一条命令仅预览实验配置。
