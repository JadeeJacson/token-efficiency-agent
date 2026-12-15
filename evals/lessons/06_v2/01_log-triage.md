# 01 · 定位日志中的未解决失败

先看 D1，再看同一种子的 D4。把同一个 test 的多次执行连起来，看重跑通过后旧失败是否失效。

先在日志里找最后有效记录，再看 owners.txt。对照 result_omitted_chars 和 fetch_success 判断模型能否找回证据。

[生成器](../../../lab/v2.py) · [判分](../../../lab/cases.py) · [策略](../../../lab/policies.py)

```powershell
python -m evals.lessons
Get-Content -Raw -Encoding UTF8 eval-runs/local/lessons/06_v2/01_log-triage.json | ConvertFrom-Json | Select-Object id,difficulty,prompt,stages
python -m lab.run --suite v2 --group log-triage --seeds 1 --matrix lab/v2.toml --only result-full preview-ref preview-ref-search
```

最后一条命令仅预览实验配置。
