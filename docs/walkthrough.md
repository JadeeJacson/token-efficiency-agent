# 三分钟走读一次 Agent 交付

[首页](../README.md) · [演示代码](../analysis/demo.py) · [源码架构](runtime-architecture.md) · [完整实测](controlcode/round2-stage-closeout.md)

在仓库根目录使用 Python 3.11+。首次运行先安装依赖。演示本身无需网络或密钥，每次在 `eval-runs/local/demo-*` 新建目录。终端第一行给出本次路径。

```bash
python -m pip install -r requirements.txt
python -m analysis.demo
```

## 第一分钟 · 为什么要检查文件

观察 `transform-1`。脚本模型先读 `nums.txt`，再写 `sum.txt`，最后回复“完成”。打开本次目录中的 `smoke/report.json`，在 `trials` 里找该题的 `execution_path` 和 `checks`。顺着 [ScriptedModel](../evals/run.py) → [执行循环](../agent/loop.py) → [任务判分](../evals/tasks.py) 看调用。回复文本、实际文件、允许的操作分别验收。三道题都应通过。

## 第二分钟 · 少给模型看什么会出错

比较 `recall/trials.csv` 中 `id=recall-000` 的三行。每一行的 `trace` 和 `outcome` 路径都相对于 `recall/`。两次读取都成功，区别在于下一次模型请求还能看到哪些信息。

| 历史策略 | 该题答案 | 8 个输入 |
|---|---|---:|
| control 保留历史 | `ID30884/X0` | 8/8 |
| drop 丢弃早期观察 | `UNKNOWN/X0` | 0/8 |
| extract 保留所需字段 | `ID30884/X0` | 8/8 |

对照[实验配置](../lab/first.toml)和[脚本模型](../lab/offline.py)。这里验证信息是否还可见。真实模型可能补读，因此还需要统计额外请求和 Token。

## 第三分钟 · 为什么要对齐进度

最后一段从公开账本复算真实模型成绩。对照 [S-H02 的逐轮记录](../eval-runs/controlcode/round2-tea-only-20261227/rounds.csv)与[缺失字段记录](../eval-runs/controlcode/round2-tea-only-20261227/issues.csv)。第 4 轮有两次写后字节核对成功，产物仍缺字段。写前版本检查防止基于过期内容修改，写后核对确认当时落盘的字节，业务验收还要检查派生产物。

新版救回两道预算停止题，同时在 S-H02 提前结束。整批少发 47 次请求，共同完成的 37 轮少发 21 次，两版都完成的 9 题反而多发 11 次。只报告整批节省会掩盖这些差异。

需要逐题核对时运行 `python -m analysis.round2`。完整私有题面和快照未公开，公开证据可复算请求、缓存命中和结果汇总。若想进一步复现工具调用，可用[公开三题预览](../evals/control_round2/pilot/README.md)检查输入与操作边界。
