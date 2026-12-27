# Runtime v1 · 留验复核

[冻结清单](freeze.json) · [分组表](panels.csv) · [评测实现](../../runtime_bench/README.md) · [完整复盘与原始版本](https://github.com/JadeeJacson/token-efficiency-agent/blob/ff79237e9f4542e96deaf676623a6932f281d3d8/docs/research/runtime-v1/README.md)

2026-12-21 的 `runtime-field.1` 使用 qwen3.8-flash，推理档位 low。公开清单和分组表来自上面的研究分支，保持原始字节。正式批次 4,892 条，其中 3,228 条严格通过。剔除含未确认请求的块后，4,825 条可比。

## 只看预先指定的留验

留验原始 816 条中 511 条严格通过。可比集排除两个配对块后剩 406 对。以下按 `phase=holdout`、`bucket=paired` 汇总。每成功成本用同组总费用除以严格通过数，包含失败消耗。

| 模块 | 基线 → 候选 | 配对数 | 严格通过 | 每成功成本变化 |
| --- | --- | ---: | ---: | ---: |
| 双文件维护 | write → choice | 48 | 36 → 42 | −11.0% |
| 历史压缩 | full → reserve | 47 | 40 → 43 | −83.2% |
| 精确编辑 | write → choice | 48 | 11 → 43 | −81.8% |
| 流程编排 | batch → flow | 48 | 32 → 33 | +16.6% |
| 规划 | direct → board | 71 | 37 → 34 | +20.9% |
| 委派 | solo → cited | 48 | 25 → 25 | +12.5% |
| 观测提示 | local → exception | 48 | 39 → 35 | +22.4% |
| 配置过滤 | all → scoped | 48 | 20 → 14 | −46.0% |

精确编辑组的整写失败大量涉及末尾换行和 CRLF。两组工具保护不同，差异不能全部归到模型选择。配置过滤即便每成功成本下降，也损失了 6 个通过项。各模块使用不同任务和策略，不作总排名。

后续 [Runtime v2](https://github.com/JadeeJacson/token-efficiency-agent/tree/ff79237e9f4542e96deaf676623a6932f281d3d8/runtime_next) 的题库和运行器独立维护。其私有材料和结果不计入 v1。
