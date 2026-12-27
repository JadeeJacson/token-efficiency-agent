# Token Efficiency Agent

**From agent runtime efficiency research to an observable coding agent, ControlCode.**

[![Offline CI](https://github.com/JadeeJacson/token-efficiency-agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/JadeeJacson/token-efficiency-agent/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-306998)](requirements.txt)
[![Architecture decisions](https://img.shields.io/badge/ADR-32-64748b)](docs/adr/README.md)

[中文](README.md) · [Design](#design) · [Evidence](#evidence-and-decisions) · [Quickstart](#offline-quickstart) · [Research index](docs/research-index.md)

TEA investigates a concrete question: **how can an agent reduce unnecessary context, model requests and execution overhead while still delivering the correct result?**

A modular Python agent loop supports controlled comparisons of tools, context, memory and recovery strategies. Results inform the development of ControlCode. Independent evaluators check file outcomes, permitted actions and delivery requirements while measuring model usage across the entire task.

| R4 · File-result routing | RM512 · Selective memory | ControlCode RC1 · Development branch |
|---|---|---|
| **−42.1%** fee per strict success · 48/48 → 48/48 | **−82.25%** fee per strict success · 47/48 → 48/48 | **66.7% → 95.2%** strict pass · 28/42 → 40/42 |

![ControlCode terminal in the amber theme](docs/control-code.svg)

<sub>Actual terminal layout rendered using a scripted local model and illustrative usage. The console uses Chinese labels. Themes and observation panels are configurable.</sub>

## Design

- **One shared loop.** Mini is the minimal tool-calling baseline; Control adds editing, search and an interactive interface. Strategies are configured or adapted rather than implemented as separate copies of the agent.
- **Delivery is a constraint.** Correct file contents, required evidence, permitted actions and the expected termination are evaluated as applicable. Fewer requests do not qualify as successful delivery on their own.
- **Account for the whole attempt.** Include cached input, auxiliary calls, additional reads and failed trials. Use paired inputs, frozen holdouts and failure analysis to choose strategies, and distinguish research candidates from product defaults.

![TEA architecture: shared agent loop and independent evaluation of outcomes and costs](docs/assets/architecture.svg)

| Module | Implementation |
|---|---|
| Model and execution loop | [Direct HTTP adapter](agent/model.py) · [Agent.run](agent/loop.py) · [tool policy](agent/policy.py) · [session log](agent/session.py) |
| Tools and context | [tools and read references](agent/tools.py) · [result delivery and snapshots](agent/delivery.py) · [editing, search and project memory](agent/capabilities.py) |
| ControlCode | [interactive composition](main.py) · [controller and monitor](control/) · [terminal rendering](ui/) · [usage metrics](agent/metrics.py) |
| Experimental evaluation | [file-task runner](evals/engine.py) · [task grading](evals/tasks.py) · [strategy matrix](lab/options.py) · [in-memory adapter](lab/runtime.py) · [separate runtime engineering benchmark](runtime_bench/) |
| Reproduction and audit | [provenance](evals/provenance.py) · [grader meta-evaluation](lab/meta.py) · [review](evals/review.py) · [archives](eval-runs/README.md) |

[Runtime architecture](docs/runtime-architecture.md) · [ControlCode guide](docs/control-code.md) · [Architecture decisions](docs/adr/README.md)

## Evidence and decisions

The comparisons below are completed, archived real-model studies. Fees are calculated from recorded usage and the configured study prices, including scored failures; they are not provider invoices. Different task sets and strategies are not combined into a single score.

### 01 · Deliver tool results according to need

R4 froze a file-routing policy: return small results in full, use head/tail previews for larger source files and sampled indexes for larger logs, and retain access to the original read snapshot.

![R4 and RM512 model fee per strict success, relative to the corresponding baseline](docs/assets/efficiency.svg)

On 48 synthetic held-out inputs, full delivery and adaptive routing both passed **48/48**. Total tokens fell from 690,306 to 308,558 and model fee per successful task decreased **42.1%**. Median paired latency increased 7.8%; 23 of 24 small 2K cases cost more. The routing policy remains a conditional candidate rather than a global default.

[Study and counterexamples](docs/r2-r4-report.md) · [Trial-level data](eval-runs/scale-r4-live-20261217/trials.csv)

### 02 · Load only relevant, valid memory records

Recovery rechecks potentially completed actions and authoritative state. Memory provides relevant records and related fields without substituting for authoritative tool evidence.

RM512 held the recovery strategy and interface fixed. On 48 paired held-out tasks with 512 valid settings and a known primary field, full memory passed **47/48** strictly and selective memory passed **48/48**. Total tokens fell 89.95% and model fee per strict success decreased **82.25%**. Both arms achieved correct task state; the sole main strict-score difference was reply format. This does not establish general semantic retrieval accuracy or an optimal size threshold.

[Closeout report](docs/research/rm512-closeout.md) · [Trial-level data](docs/research/evidence/rm512.csv) · [Decision record](docs/adr/32-structured-memory.md)

### 03 · Integrate experimental strategies into ControlCode

On top of the shared runtime, the first-round candidate combines version checks, explicit delivery obligations, reuse of existing evidence and bounded additional reads. [RC1 development results](https://github.com/JadeeJacson/token-efficiency-agent/blob/fbcbb952b636f545d1ac07ff907038546307596b/docs/controlcode/round1-release.md) cover 14 regression cases, each independently sampled three times per arm.

![ControlCode RC1: strict delivery and model fee per strict success across three arms](docs/assets/rc1.svg)

Original Control, verification only and verification with direct additional reads passed **28/42, 33/42 and 40/42**, respectively. The combined arm reduced fee per strict success by 7.09% against verification only, but increased it by 14.17% against original Control. Multi-file case C2 remained 1/3. RC1 is frozen as a candidate for the next round; main's default behavior was not changed. This development panel is not an external benchmark score. The independent system comparison will be reported separately after execution and audit.

[RC1 report](https://github.com/JadeeJacson/token-efficiency-agent/blob/fbcbb952b636f545d1ac07ff907038546307596b/docs/controlcode/round1-release.md) · [126 trial records](https://github.com/JadeeJacson/token-efficiency-agent/blob/fbcbb952b636f545d1ac07ff907038546307596b/docs/controlcode/evidence/round1-release-live.csv)

### Evaluation infrastructure

Each trial fixes initial materials and allowed operations, isolates its file or simulated workspace, and records outcome, format, compliance, applicable process requirements, requests, tokens, caching and latency. Fingerprints identify dataset, grader, configuration and runtime. Scripted runs test mechanism and grader behavior; real-model trials measure model-dependent outcomes.

[Evaluation protocol](docs/evaluation-protocol.md) · [Pilot88 catalog](docs/pilot88-catalog.md) · [Runtime engineering benchmark](runtime_bench/README.md) · [Research and evidence index](docs/research-index.md)

## Offline quickstart

Python 3.11+. No API key is required for these offline commands.

```powershell
python -m pip install -r requirements.txt pytest
python -m pytest -q
python -m evals.run --offline
python -m lab.run --offline --matrix lab/first.toml --only control drop extract --group recall --out eval-runs/local/quickstart
python -m lab.results eval-runs/local/quickstart
```

Expected file smoke result: 3/3. The eight-input recall comparison is expected to produce **8, 0, 8**, a scripted information-visibility check rather than a model win rate. Use a new output directory when repeating experiments. [Windows CI](https://github.com/JadeeJacson/token-efficiency-agent/actions/workflows/ci.yml) requires Python 3.12 and 3.13; 3.11 is non-blocking.

Recompute the first two archived studies without model calls:

```powershell
python -m analysis.r4_baseline
python -m analysis.rm512_closeout
```

## Use ControlCode

Follow the [model configuration guide](docs/evaluation.md#连接模型). Keep real keys in local environment variables. This example requires a compatible local service with tool calling enabled.

```powershell
python main.py --config config.example.toml --profile local
```

Control is the default preset. Use `--agent mini` for the minimal loop or `--plain` for a scrolling terminal. F1 lists shortcuts, F2 selects observations, F3 collapses the panel, and `/ui eval` exposes the task trace. Project memory is opt-in.

The interactive shell and file tools can modify real files. Use a dedicated workspace and keep confirmations enabled; exported sessions can contain source text. Online providers may charge for requests. [ControlCode guide](docs/control-code.md) · [Tool-result delivery](docs/runtime-architecture.md)

## Research and versions

[Research plan](docs/research-plan.md) · [Complete experiment index](docs/research-index.md) · [Architecture decisions](docs/adr/README.md) · [Archive and reproduction](eval-runs/README.md)

Runtime behavior, strategy candidates and datasets are versioned separately. Original scores, failure cases and source revisions are retained. Independent system comparisons will be published under their own frozen protocols rather than combined with historical mechanism tests.
