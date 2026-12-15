# 03 · 选择符合约束的版本

先看 D1，再看同一种子的 D4。先列候选，再依次应用版本约束、撤回标记和公告。

检查代理能否读到排除候选所需的全部文件。对照 schema 和各字段检查，区分格式与选错版本。

[生成器](../../../lab/v2.py) · [判分](../../../lab/cases.py) · [策略](../../../lab/policies.py)

```powershell
python -m evals.lessons
Get-Content -Raw -Encoding UTF8 eval-runs/local/lessons/06_v2/03_manifest-record.json | ConvertFrom-Json | Select-Object id,difficulty,prompt,stages
python -m lab.run --suite v2 --group manifest-record --seeds 1 --matrix lab/v2.toml --only result-full preview-ref preview-ref-search
```

最后一条命令仅预览实验配置。
