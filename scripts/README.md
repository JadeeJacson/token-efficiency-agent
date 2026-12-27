# Windows 批量入口

在仓库根目录创建 `.venv`，安装 `requirements.txt` 和 `pytest`。脚本使用仓库内的 `.venv\Scripts\python.exe`。下列命令只做本地检查或预览。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt pytest
.\scripts\run-all-evals.ps1 -FreeOnly
.\scripts\run-model-eval.ps1 -FreeOnly
.\scripts\run-paired-eval.ps1 -FreeOnly
```

| 入口 | 功能 |
| --- | --- |
| [run-all-evals.ps1](run-all-evals.ps1) | 项目回归与早期 V1、Lab 矩阵 |
| [run-model-eval.ps1](run-model-eval.ps1) | 模型、思考预算、协作和缓存研究 |
| [run-paired-eval.ps1](run-paired-eval.ps1) | 同源成对输入与难题。`-OfflineOnly` 使用固定脚本运行 |

`-Live` 会请求真实模型并可能计费。先检查配置、题量、调用上限与批次名称。已有批次保留原路径，保持原实现、原配置和标签才可续跑。Dev12 的独立 Linux 入口见[四系统手册](../evals/control_round2/pilot/README.md)。
