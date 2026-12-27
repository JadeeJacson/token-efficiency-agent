# M05 v1：PR #3 公开开发集

[正式研究协议](../../../docs/m05-evaluation-v1.md)

- `dev.jsonl`：16 道开发题（含开发判分目标）；不代表 64 道正式留出题。不要把 `outputs` 传给模型。
- `pilot_ids.json`：6 道开发试跑题。
- `matrix_pr3.toml`：PR #3 原生四组的**接口冒烟配置**，不声称可运行完整五组研究。原生 search 仍暴露 fetch，不能冒充正式 S。
- `matrix_m05.toml`：正式五组配置（full/truncate/page/search/hybrid）。S 只准搜索（`preview_ref_search_only`），H 为搜索＋一次有界兜底（`preview_ref_hybrid`），全组启用 9,000 字符累计交付上限、防绕过守卫与事件记录，守卫实现在 `lab/runtime.py` 与 `lab/policies.py`，离线门禁测试见 `tests/evaluation/test_m05.py`。阶段 1 用 `--only full truncate hybrid` 加 6 个 `--id`（pilot 题号）选子集。
- `locked.sha256`：私下封存的正式输入及独立判分文件的 SHA-256；这里不发布留出集、答案、生成器或留出种子。

从仓库根目录执行，不需要 API 密钥（输出目录请用新的路径）：

```sh
PYTHONPATH=. python evals/suites/m05_v1/verify_pr3.py --out /tmp/m05-pr3-smoke
```

它走 `evals.matrix.trial` → `evals.engine.run_trial` → `evals.tasks.assess`，验证加载、模型可见首包预算、独立批次的先读后写、轨迹和报告。只测试接口，不把脚本结果当模型指标。
