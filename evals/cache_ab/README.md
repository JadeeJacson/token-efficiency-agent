# TEA 长消息缓存对照

本入口不需要 Docker、其他 Agent、旧账本或私有题库。建议在专用的 Linux 非 root 用户下使用 Python 3.11 以上版本。需要系统命令 bwrap（Debian 或 Ubuntu 的 bubblewrap 包）和可用的用户命名空间。它只为 Bash 创建隔离环境，挂载系统工具和当题临时工作区，关闭网络。Python 计量进程在宿主机运行。请用干净的实验机，避免在系统工具目录放置敏感材料。无隔离能力会停止。

从仓库根目录执行。已有 Python 环境可以略过虚拟环境创建。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt pytest
python -m evals.cache_ab --check
python -m evals.cache_ab --live
```

无参数只显示计划。--check 不访问模型，验证输入摘要、命令隔离、标签、压缩回执、引用过期、恢复和模拟账本。--live 自动先做同样的检查，再在终端隐藏输入 Qwen 密钥。空回车取消。长会话建议在 tmux 内执行。日志独占目录，禁止重复启动。遇到未知扣费或中断先查账，不能删除目录重试。

按 O、A、AB 顺序各跑一次 D-P01。三组均保留 Bash，关闭合并读取提示。每组至多 7 个用户轮次、80 个请求、360 万累计 token、1 元，1200 秒后不再发起新请求。固定 qwen3.8-flash、low、输出预留 12288。每百万 token 未命中输入 0.8 元、缓存 0.1 元、输出 2.7 元，按本次沿用的费率记账。总计最多 3 元，起始预算 7.6684213 元，前提是没有另开并行批次。

```bash
python -m evals.cache_ab --report
```

查看 eval-runs/local/cache-ab-02/summary.csv、各版本 report.json 和 journal.jsonl。报告不保存密钥、模型正文和原始命令。报告按请求序号关联时间、计量和前缀，可用于逐轮分析。日志位于 Git 忽略目录。--report 仅离线查账。

public.json 只含已用开发题的公开输入，按轮投放。评分在宿主端通过严格 JSON 解析、规范化内容摘要和文件变更范围完成。三组使用同版本代码、独立临时工作区和会话。与之前四方容器运行环境不同，结果限本批内部比较。详见 [ADR-38](../../docs/adr/38-cache-history.md)。
