# TEA · Token Efficiency Agent

[![Offline CI](https://github.com/JadeeJacson/token-efficiency-agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/JadeeJacson/token-efficiency-agent/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-306998)](requirements.txt)
[中文](README.md) · [Offline quickstart](#offline-quickstart) · [Research index](docs/research-index.md) · [Evidence](eval-runs/README.md)

**How many model calls does it take to finish the same task correctly?** TEA includes a Python coding assistant, Control Code, and an evaluation toolkit. Graders check files, permitted actions and task-specific requirements at each turn. The accounting includes failures, retries and auxiliary requests.

## Four coding agents on one model

Selfset Dev12 contains eight engineering tasks, two instruction-boundary cases and two long-message stress tests. Each system used its native tools with `qwen3.8-flash` at low reasoning effort. The original four systems ran on December 26, 2026. Only the revised TEA configuration ran again on December 27. Each configuration had one attempt per task.

![Dev12 task success, estimated total cost and billed requests](docs/assets/dev12.svg)

| System | All tasks | Engineering | Tokens | CNY per success |
|---|---:|---:|---:|---:|
| Pi | 12/12 | 8/8 | 5,485,248 | 0.0906 |
| **TEA retest** | **11/12** | **7/8** | **6,567,391** | **0.1172** |
| DeepSeek Harness | 11/12 | 8/8 | 7,525,592 | 0.1270 |
| MiniMax Code | 10/12 | 7/8 | 8,516,588 | 0.1564 |
| TEA original | 10/12 | 7/8 | 8,265,571 | 0.1620 |

TEA added a prompt for batching independent reads and a local check of the bytes written. Billed requests fell from **304 to 257** and estimated batch cost fell **20.39%**. Both previous budget stops became successes. A missing field on turn four of S-H02 caused an early exit, which also reduced the work billed.

- Across the **37 turns both versions passed** before either stopped, task requests fell from 258 to 237 and cost fell 17.9%.
- Across the **nine tasks both completed**, requests rose from 130 to 141. The original 17-turn target could not be verified after the regression.
- TEA alone completed **3/4** additional Similar4 tasks. One long task exhausted its token budget on the last turn.

These development runs cannot establish a general ranking or isolate a single feature's effect. [Protocol](docs/controlcode/protocol.md) · [Analysis](docs/controlcode/round2-stage-closeout.md) · [Per-task results](eval-runs/controlcode/round2-tea-only-20261227/compare.md) · [Recalculation](analysis/round2.py)

## Offline quickstart

Use Python 3.11+ from the repository root. No model credentials are needed.

```bash
python -m pip install -r requirements.txt
python -m analysis.demo
```

Each run creates a new report under `eval-runs/local/`. Expect three scripted file tasks to pass. On eight recall inputs, keeping, dropping and extracting earlier evidence produce **8, 0 and 8** passes. The final section checks archived usage and costs without replaying private tasks. [Walkthrough](docs/walkthrough.md) · [Maintenance](docs/maintenance.md)

## How the runtime works

![Shared agent loop, host permissions and independent grading](docs/assets/architecture.svg)

Mini and Control share [Agent.run](agent/loop.py), [model transport](agent/model.py) and [tool policy](agent/policy.py). Control adds editing and search. The [candidate](agent/candidate.py) can group read requests while preserving individual permission checks. [Write verification](agent/guarded_files.py) checks bytes at one point in time. Business rules and cross-file consistency need separate tests. The retest configuration is opt-in and the [default preset](agent/presets.py) remains unchanged.

## Earlier controlled studies

![R4 and RM512 estimated model fee per strict success](docs/assets/efficiency.svg)

- [R4](docs/r2-r4-report.md) compared full reads with adaptive routing. Both passed 48/48 held-out inputs. Adaptive routing reduced total tokens by 55.3% and cost per success by 42.1%. Median paired latency rose 7.8%, and 23 of 24 small inputs cost more.
- [RM512](docs/research/rm512-closeout.md) compared full and selective memory for 512 valid settings with a known primary field. Both reached the correct business state. One reply-format failure explains the strict pass difference. Cost per strict success fell 82.25% in this specific setting.

![RC1 delivery and cost across three development configurations](docs/assets/rc1.svg)

[RC1](docs/controlcode/round1-release.md) used 14 development cases and three samples per case per configuration. Verification plus direct reads passed 40/42, up from 28/42 for the original. Cost per success rose 14.17% against the original. Cross-file case C2 passed once in three attempts. [126 trial records](eval-runs/controlcode/round1-release-live.csv)

## Interactive terminal

![Control Code interface with a scripted local conversation and illustrative usage](docs/assets/control-code.svg)

Configure a [tool-capable endpoint](docs/evaluation.md#连接模型) before starting the interactive console. Chinese labels are used in the terminal.

```bash
python main.py --config config.example.toml --profile local
```

Use a dedicated workspace and keep confirmations enabled. Commands and edits can change real files. Sessions can contain source text and online requests can incur charges. [User guide](docs/control-code.md) · [Architecture decisions](docs/adr/README.md) · [Test suites](evals/README.md)
