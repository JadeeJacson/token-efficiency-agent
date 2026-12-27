# 评测结果与原始证据

[结果总览](../docs/results.md) · [评测入口](../evals/README.md) · [口径和复核步骤](../docs/evaluation.md)

按研究问题查原始记录。每批保留当时的策略、判分和排除规则。下表的“试次”可能含同题重复、不同实验组和脚本对照，不能直接当作独立题数。

| 批次 | 保存内容 | 可核对的范围 |
| --- | --- | --- |
| [Selfset Dev12](controlcode/round2-dev12/) | 首版汇总、对齐轮次、单组离线检查 | [四方全表](controlcode/round2-dev12-full-20261226/)和[新版复测](controlcode/round2-tea-only-20261227/)分开保存 |
| [Similar4](controlcode/round2-similar4-20261227/) | 新版 4 道补充题 | 只跑 TEA，不并入 Dev12 |
| [Selfset 三题试跑](controlcode/round2-pilot-20261226/) | 逐题、逐轮、请求、用量及版本 | 四系统 × 3 题。与 Dev12 分开 |
| [Control Code 第一轮](controlcode/) | 初版、修订、专项、核验与发布回归 | RC1 的 14 题 × 3 次 × 3 组 |
| [Runtime v1](runtime-v1/) | 冻结清单和公开分组表 | 4,892 条正式试次，4,825 条进入可比组 |
| [恢复与记忆](recovery-memory/) | R6.2 / R7.2 聚合数据、RM512 的逐项表与来源摘要 | RM512 共 112 对，主留验 48 对 |
| [R5B.5](r5b5-live-20261218/) · [R5B](r5b-dev-20261218/) | 文件交付、契约与修复 | 696 条组合验证，444 条开发试次 |
| [R5A.5](r5a5-live-20261218/) · [R5A](r5a-live-20261217/) | 工具发现与门控 | 672 条确认等试次，918 条开发和留验试次 |
| [R4](scale-r4-live-20261217/) | 逐项指标、冻结规则、排除标记 | 1,020 条中 1,018 条有效 |
| [R3](scale-r3-live-20261217/) | 两份原始 ZIP 与诊断页 | 97 个输入，343 次运行 |
| [早期批次](history/index.csv) | V1、V2.1、M05、Pilot88 和探索记录 | 44 批的内容摘要，随仓库保留 5 批 |
| [离线对照](offline/) | 固定脚本的分组和配对结果 | 只验证机制，不计入模型成绩 |

## 查看历史

默认只校验随仓库分发的 [early.zip](history/early.zip)。完整 Git 克隆可从[整理前的只读快照](https://github.com/JadeeJacson/token-efficiency-agent/tree/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/eval-runs)核对其余 39 个批次。下列命令从仓库根目录运行，全程离线，不切换分支。

```bash
python -m analysis.history
python -m analysis.history --all
python -m analysis.history --restore sandbox-all-20261215
```

浅克隆或源码 ZIP 缺少旧提交时，第二、三条可以追加 `--bundle /path/to/TEA-eval-history-04ba6c1.zip`。单批恢复写入 `eval-runs/local/restored/<批次名>/`，遇到同名目录会停止。校验按相对路径排序，依次拼接 UTF-8 路径、零字节与文件 SHA-256 原始摘要，再计算整个批次的 SHA-256。批次索引合计 10,648 个文件，包含未完成的历史运行。

## 新产物如何留存

- 日常结果写入 `eval-runs/local/`。未登记的批次目录默认被 Git 忽略。旧脚本仍可按原路径和标签续跑。
- [归档工具](archive/README.md)生成索引、相对路径和校验值。整理后按批次提交，公开前检查凭据、本机路径、原始请求与私有材料。
- R4 以后许多批次只公开脱敏表和原包指纹。公开表能复算统计量，逐题重判仍需要匹配的原始包。校验值只证明内容一致。
