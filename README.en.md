# TEA · Token Efficiency Agent

[![Offline CI](https://github.com/JadeeJacson/token-efficiency-agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/JadeeJacson/token-efficiency-agent/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-306998)](requirements.txt)
[中文](README.md) · [Install and try](#install-and-try-control-code) · [Architecture](#architecture) · [Strategies](#strategy-experiments) · [Runtime](#engineering-holdout) · [Four agents](#four-agent-comparison) · [Offline quickstart](#offline-quickstart)

**An evaluation workbench for coding agents.** When a context strategy uses fewer tokens, did the agent read more efficiently or simply fail earlier? TEA aligns file checks, tool traces and model usage turn by turn so you can inspect the difference.

## Install and try Control Code

You need Git, Python 3.11 or later, and an OpenAI-compatible Chat Completions service that supports tool calls. No hosted model is included; a remote service requires its API base URL, model ID and key.

Windows PowerShell:

```powershell
git clone https://github.com/JadeeJacson/token-efficiency-agent.git
cd token-efficiency-agent
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py --tea
```

macOS / Linux:

```bash
git clone https://github.com/JadeeJacson/token-efficiency-agent.git
cd token-efficiency-agent
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python main.py --tea
```

On first launch, enter a service name, API base URL and key in the setup form. Press **Tab** to move between fields. Leaving the key field sends a request with the key to the supplied URL's `/models` endpoint. Select a returned model with the arrow keys or enter a model ID manually; reasoning effort can be left empty. Tab to “保存并切换” (save and switch) and press Enter. On Windows, use Space to choose whether to save the key in the current user's system credential manager. On other platforms, a key entered in the form lasts only for the current process.

Enter `/status` and look for `control-tea`. Use `/setup` to change services, `/profile` to list them, and `/model MODEL_ID` to switch models. F5 / F6 select a reasoning or tool block, F7 expands it, and F8 returns to the latest output. Add `--cwd "project path"` to work in another project. The [terminal guide](docs/control-code.md) has more details; the TUI currently uses Chinese labels.

Conversation and tool-read content are sent to the selected model service and may incur charges. The default policy allows reads and new files, and asks before overwrites, edits and commands. This approval mechanism is not an operating-system sandbox; start in a trusted test directory.

## Architecture

![Trial design, isolated execution, grading and audit across three execution environments](docs/assets/architecture.svg)

| Question | Execution path | Evidence |
|---|---|---|
| What changes with a single policy? | [File tasks](evals/engine.py) and the [Lab matrix](lab/first.toml) share [Agent.run](agent/loop.py) across temporary directories and in-memory environments. | [Graders](evals/tasks.py) check artifacts, format, scope and required process evidence. |
| How do mechanisms interact? | [Runtime](runtime_bench/README.md) reuses model transport and usage accounting with separate tools, scheduling and fault injection. | [Reference outputs and counterexamples](evals/suites/runtime_examples/README.md) test the grader. Comparisons pair the same inputs. |
| Can the complete agent deliver over many turns? | [Selfset](docs/controlcode/protocol.md) introduces instructions and external updates one turn at a time. Four CLI clients keep their native tools. | The host checks files and semantics. An [independent audit](analysis/round2.py) reconciles usage and stop reasons. |

### What the workbench measures

| Dimension | Measures where available |
|---|---|
| Delivery | Strict task and turn passes, content, format, file diffs, semantic tests, completion, first attempt and post-repair outcomes |
| Permissions and reliability | Write scope, protected files, disallowed actions, stale references, version conflicts, duplicate effects, recovery, budget stops and infrastructure errors |
| Model and cache | Input, cached and uncached input, output, reported reasoning tokens, total and per-success tokens, peak request input, prefix changes |
| Tools and context | Task and auxiliary requests, top-level calls, path rereads, repeated arguments within a turn, read batches, verified writes, truncation, retrieval, compression and retries |
| Timing and stability | Time to first delta, model and tool time, task P50/P95, paired wins and losses, pass@k and pass^k for repeats, stratified results and paired intervals |

**Input cache hit rate = total cached input tokens / total input tokens.** Cached tokens are already part of input. Tokens per success divide total usage, including valid failures, by the number of strict passes.

[Metric tables](docs/metrics.en.md) · [Test suites](evals/README.md) · [Grading examples](docs/evaluation.md) · [Protocol](docs/evaluation-protocol.md) · [Archive](eval-runs/README.md)

## Strategy experiments

[V1 and V2.1](evals/README.md) establish file and multi-turn checks. Scripted probes test the graders before live comparisons. [Pilot88](evals/pilot/CATALOG.md) distinguishes 385 model trials, 52 scripted probes and six skips. Each row below compares one baseline and one candidate on the same inputs.

![Eight experiments showing strict passes, total tokens, requests and weighted input cache hits](docs/assets/efficiency.svg)

### Reading and tool discovery

- **[R2–R4 · File size](docs/r2-r4-report.md)** Small files stay intact. Large source files use head and tail previews, logs use a sampled index, and snapshots allow retrieval. Both arms passed 48/48 new inputs. Adaptive routing cut total tokens **55.3%**, while requests rose from 144 to 171 and median paired latency increased 7.8%.
- **[R5A · Tool selection](eval-runs/r5a-live-20261217/)** Model-guided routing, hybrid top-three retrieval and tool descriptions in receipts raised passes from 15/22 to 20/22 on file delivery with two follow-up queries. The candidate used 68 extra calls.
- **[R5A.5 · Snapshot access](eval-runs/r5a5-live-20261218/)** Offering retrieval only when a snapshot existed and adding a receipt hint preserved 30/30 passes. Tokens fell from 270,481 to 253,501.

### Intervention, recovery and memory

- **[R5B / B.5 · When to intervene](docs/r5-report.md)** An unconditional stop reminder broke five of 12 correct deliveries. Later checks target verifiable defects. On a separate combined holdout both arms produced correct artifacts. Compliance accounted for the change from 57/60 to 60/60.
- **[R6.2 · Recovery](docs/research/recovery-memory-closeout.md)** Rechecking action status and suggesting the next step moved passes from 76/80 to 80/80 at 140 requests each. Output fell from 17,438 to 6,923 tokens.
- **[R7.2 / RM512 · Memory](docs/research/rm512-closeout.md)** Selective loading passed 95/96 in R7.2. On the repeated subset it passed all three attempts on 20/24 inputs versus 22/24 for full loading. In a separate 48-pair holdout with 512 active settings and a known primary field, selective loading reduced total tokens **89.95%**. Both arms reached the correct state. One reply-format error explains the strict pass difference.

[Input, output and cache breakdown](docs/metrics.en.md#strategy-studies) · [Research index](docs/research-index.md) · [Stage results](docs/results.md)

## Engineering holdout

[Runtime v1](eval-runs/runtime-v1/) covers [48 prototypes](runtime_bench/catalog.md) in eight modules. Of 4,892 formal trials, 4,825 were comparable. The chart shows only the **406 holdout pairs** remaining after excluding blocks with unresolved requests.

![Eight runtime modules. History compression improved delivery while planning, observability and filtering lost passes](docs/assets/runtime.svg)

History compression reduced usage from 5.49M to 0.70M tokens and improved strict delivery from 40/47 to 43/47. Configuration filtering also cut tokens by about 84%, yet lost six passes. In targeted editing the tools handled final newlines and CRLF differently, limiting attribution. The [panel data](eval-runs/runtime-v1/panels.csv) include artifact checks, requests, delegation and compression.

## Assembling Control Code

[Control Code](docs/control-code.md) shares Mini's execution loop and adds search, editing and interactive approval. [Presets](agent/presets.py) allow testing combined strategies before changing defaults.

![RC1 strict passes and total tokens for the original, verification only and verification with direct reads](docs/assets/rc1.svg)

[RC1](docs/controlcode/round1-release.md) combined version checks, evidence reuse and bounded reads. It gained 12 passes over the original. Cross-file task C2 still passed only once in three attempts. A [cache experiment](docs/adr/38-cache-history.md) then moved transient references out of historical messages and stabilized turn labels and receipts. Cache hits on the first request of a new turn were about 75–84% across five groups. This window differs from the batch-wide rate below.

After the four-way trial, TEA added [a prompt for batching independent reads and a local write check](docs/adr/40-tea-write-receipts.md). Each read is checked against the policy and is allowed by default. The write check runs only when reading is allowed.

**Try TEA in Control Code.** After [configuring a model](docs/control-code.md#快速上手), run `python main.py --tea` and check for `control-tea` in `/status`. Running `python main.py` still selects the default Control preset.

## Four-agent comparison

Selfset Dev contains 42 tasks and 207 turns. Dev12 selected **12 tasks with 47 planned turns**. Each configuration ran once per task with `qwen3.8-flash`, low reasoning and common limits. All four systems ran on December 26, 2026. Only TEA ran again the following day. The chart and table use the TEA retest.

![Pi passed all tasks. TEA failed a long workflow, DeepSeek Harness a stress case, and MiniMax Code one of each](docs/assets/dev12.svg)

| System | Tasks | Engineering | Calls | Tokens | Cache hit | Tokens/pass | P50 s |
|---|---:|---:|---:|---:|---:|---:|---:|
| Pi | 12/12 | 8/8 | 197 | 5,485,248 | 91.73% | 457,104 | 118.1 |
| **TEA retest** | **11/12** | **7/8** | **257** | **6,567,391** | **92.76%** | **597,036** | **123.2** |
| DeepSeek Harness | 11/12 | 8/8 | 225 | 7,525,592 | 93.14% | 684,145 | 136.4 |
| MiniMax Code | 10/12 | 7/8 | 205 | 8,516,588 | 93.17% | 851,659 | 146.4 |

[Full metrics](docs/metrics.en.md#selfset-dev12) include category scores, attempted and passed turns, P95, token breakdowns, auxiliary requests, rereads and stops. One native tool call can do multiple operations.

### Where did the 47 fewer calls come from?

| Scope | Original | Retest |
|---|---:|---:|
| Whole tasks passed | 10/12 | 11/12 |
| Batch requests / total tokens | 304 / 8,265,571 | 257 / 6,567,391 |
| Input cache hit rate | 93.09% | 92.76% |
| Task requests on 37 shared successful turns | 258 | 237 |
| Task requests on nine tasks both completed | 130 | 141 |

Total tokens fell **20.5%** while the overall hit rate edged down. For task calls in the TEA retest, the first request of each turn hit **80.64%** of input tokens versus **96.68%** on subsequent requests. New user input can change the cacheable share at turn boundaries.

TEA recovered both budget stops but missed a derived field on turn four of S-H02, skipping the last six turns. Two writes passed byte checks on that turn. **Cross-file business rules still needed independent verification.** The planned 17-turn target could not be verified. TEA alone completed 3/4 Similar4 tasks. Single-run development results cannot isolate a feature's effect or establish a general ranking.

[Protocol](docs/controlcode/protocol.md) · [Retest analysis](docs/controlcode/round2-stage-closeout.md) · [Per-task evidence](eval-runs/controlcode/round2-tea-only-20261227/) · [Similar4](eval-runs/controlcode/round2-similar4-20261227/)

## Offline quickstart

Use Python 3.11+ from the repository root. No model key is needed.

```bash
python -m pip install -r requirements.txt
python -m analysis.demo
```

The [three-minute tour](docs/walkthrough.md) runs three file tasks, compares keeping, dropping and extracting earlier observations, then checks the archived comparison. Expect 3/3 and 8/0/8. Private tasks and original workspaces are unavailable for full regrading.

[Terminal guide](docs/control-code.md) · [Evaluation commands](evals/README.md) · [Regression and figure generation](docs/maintenance.md) · [Design decisions](docs/adr/README.md) · [Documentation](docs/README.md)
