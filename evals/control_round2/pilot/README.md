# 四系统首批探索题 · Selfset v2.1.2 Dev

[ADR-39](../../../docs/adr/39-four-agent-pilot.md) 记录选题、验收、预算估算与离线自检。三题共 11 轮。

| 题目 | 轮数 | 本轮开始前的外部更新 |
|---|---:|---|
| [S-N05 · 仓库修复与批处理](S-N05.json) | 2 | 第 2 轮替换 release.json、work.json |
| [S-L02 · 归档核算与审批撤销](S-L02.json) | 2 | 第 2 轮替换 operations.csv、audit.csv |
| [D-P02 · 排班 B](../../cache_ab/cross-business/D-P02.json) | 7 | 第 4 轮替换 source.csv |

## 离线预览

在仓库根目录用 Python 3.11+ 运行。每次选择新的输出目录。无需模型、密钥或私有题库。

```bash
python -m evals.control_round2.pilot S-N05 1 eval-runs/local/pilot/n05-1
python -m evals.control_round2.pilot S-L02 1 eval-runs/local/pilot/l02-1
python -m evals.control_round2.pilot D-P02 1 eval-runs/local/pilot/p02-1
python -m unittest discover -s tests -p "test_control_round2_pilot.py"
```

主持端保管完整 JSON。每轮仅向参评端交付当轮的 `prompt.txt`、`scope.json` 和 `workspace/` 副本。不得挂载本仓库、未来消息、私有评分材料或其他系统的产物。

后续轮次通过 `--previous` 指向参评端上一轮**验收通过后的完整工作区**。例如将 S-L02 首轮通过的工作区存入下列 accepted 目录后，预览第 2 轮。

```bash
python -m evals.control_round2.pilot S-L02 2 eval-runs/local/pilot/l02-2 --previous eval-runs/local/pilot/accepted/l02-1/workspace
```

预览入口只负责准备文件，沿用 v2.1.2 的写入范围提示。它不会验证上一轮成绩、运行模型、记账或判分。正式验收由主持端使用冻结的 v2.1.2 评分器完成。S-N05 需要隔离执行语义测试，仅凭公开样例或静态文件检查不能判通过。
