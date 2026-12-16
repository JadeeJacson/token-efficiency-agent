# Lab 实验矩阵

[文件评测](evaluation.md)操作临时目录。Lab 用内存文件、实验工具和独立提示，适合控制变量。两者共用[运行与判分链路](runtime-architecture.md)，策略效果须在同一环境内比较。

## 选择入口

| 想验证什么 | 命令选项或文档 |
|---|---|
| 单个机制 | [第一组](../lab/first.toml)和[第二组](../lab/second.toml)配合 `--only` 选组。离线例子见[首页](../README.md#离线跑通) |
| 两项改动是否相互影响 | [配对实验](paired.md)用 `--study` 运行既有四格对照 |
| 工具结果与上下文 | [v2 矩阵](../lab/v2.toml)与[历史校准](evaluation-v2-design.md)，开发题与桥接题分开 |
| 模型、思考预算、辅助调用 | [模型实验](models.md)走独立入口 `lab.models` |
| 验收规则能否识别已知错误 | `python -m lab.meta`，默认检查 core 与 probes。构造样本通过后仍需人工复核真实输出 |

## 预览与运行

以下只预览题数和调用上界，不请求模型。

```powershell
python -m evals.run matrix --matrix lab/first.toml --only control drop extract --group recall --seeds 2
python -m evals.run matrix --study pipeline --group settlement --seeds 2
python -m evals.run matrix --suite v2 --matrix lab/v2.toml --only result-full --seeds 1
```

- `--preset`、`--matrix`、`--study` 三选一。[六个预设](../lab/options.py)用于比较整套配置。单因素实验先核对每组最终生效的 options。`--set key=value` 覆盖所有组，不能覆盖 study 的实验轴。
- 默认 probes 有 13 个模板，`--seeds` 控制参数实例数，`--repeat` 重复同一题。`--group` 选模板，`--split` 选子集，`--limit` 限题数。配对题的上限须为偶数。
- 加 `--offline` 才执行固定脚本，仅支持 probes 和 paired。使用 `--config config.example.toml --profile local` 会请求已配置的模型，可能计费，详见[配置说明](evaluation.md#连接模型)。
- `--workers` 控制并行试次。`--minutes` 到期后停止调度，已开始的试次继续运行。`--max-tokens` 限制每次生成。请求上界不含网络重试。

## 读报告和续跑

用新的 `--out` 目录，省略时写入 Git 忽略的 `eval-runs/local/`。先核对根目录的 `manifest.json` 和 `tasks.json`，再看各组 `report.json`、`traces/` 与 `outcomes/`。

```powershell
python -m lab.results eval-runs/local/quickstart
python -m evals.run --compare eval-runs/local/quickstart/control eval-runs/local/quickstart/extract
```

上例读取[首页](../README.md#离线跑通)的产物。`lab.results` 复核终态并导出 `trials.csv`，原始分数保留。合格的配对批次另生成 `effects.csv`。查看一题时从 CSV 跳到对应的轨迹和终态。

中断后在原命令上指定原 `--out` 并加 `--resume`。保留已完成的通过和失败，重新处理运行错误。版本、题目或实验组改变时另开目录。禁止两个进程同时写同一批次。

## 其他入口

`python -m evals.desk chain-4` 创建独立目录，供外部客户端手动交卷，只核对终态。没有工具轨迹时无法验证读写先后。

[公开数据导入](../lab/public.py)会联网下载并校验原件，也可用 `--source` 指向已有文件。下面生成本地改编题并自检，BFCL 只判一次函数预测，GSM8K 核对数值。均不可直接与官方榜单比较。

```powershell
python -m lab.public --size 64 --out eval-runs/local/public
python -m lab.meta --suite core probes eval-runs/local/public/bfcl.jsonl eval-runs/local/public/gsm.jsonl
```

[历史离线结果](offline-check.md) · [策略参数与约束](../lab/options.py) · [归档](../eval-runs/README.md)
