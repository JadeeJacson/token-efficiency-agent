# Round 2: grader-only dev calibration

Status: calibration runner and strict scoring-gate unit tests implemented; real environments must be verified individually before admitting any task. This is not an agent benchmark or a live model test.

- The input is the previously pinned local dev.parquet and the public projection. Only the five existing candidate IDs are admitted. All private grading data, Docker logs, patch and test artifacts remain under ignored eval-runs/local/cc-r2-prep/scoring/; never mount that tree into a contestant container or provide any test patch, gold patch, or scoring details to a model.
- Use the official SWE-bench harness 4.0.4 (https://github.com/SWE-bench/SWE-bench/tree/v4.0.4). Its empty patch path skips empty predictions. For baseline calibration, make a single inert hidden marker text file (no source/test change) and run the same official hidden test suite as the reference-patch run. Each gets a separate fresh container and unique run ID. No API call, no remote grading service.
- Require an explicit FAIL_TO_PASS failed test plus all expected tests observed, all PASS_TO_PASS tests maintained, and an unresolved baseline. Gold requires all FAIL_TO_PASS and PASS_TO_PASS tests to pass and official resolution. Error/missing-test/missing-report/timeout is not a known failure. Gate tests exercise these cases. Logs remain private; summary records counts, report/log hashes, exact image ID and registry digest. The official controller's container creation is constrained to no network, no extra capabilities or mounts, 3 GiB RAM, 2 CPUs, 180 processes, and no-new-privileges.
- Serial execution (one instance at a time), 600s per test run by default. Start with one candidate, verify disk/resource constraints, then continue. Official remote image namespace is attempted by default; --local-build explicitly opts into the official recipe for an unavailable image (which can be costly and requires network/adequate Docker storage). Never prune user images. No contestant access to Docker socket.

Windows host preparation can validate candidate data and gate tests. SWE-bench 4.0.4 imports POSIX resource via prepare_images.py, which is unavailable on Windows; the actual scorer must run on native Linux or existing WSL. Windows-only preflight (no --execute):

```powershell
$env:UV_CACHE_DIR = Join-Path (Get-Location) 'eval-runs/local/cc-r2-prep/scoring/uv-cache'
$env:UV_PYTHON_DOWNLOADS = 'never'
uv run --no-project --python .\.venv\Scripts\python.exe --with swebench==4.0.4 --with duckdb==2.0.1 python -B -X utf8 -m evals.control_round2.scoring_calibrate
.\.venv\Scripts\python.exe -B -X utf8 -m unittest -v evals.control_round2.scoring_test
```

A run reports verified only if both actual controls satisfy the gate. An environment or dependency failure is not a scored model result. Real model preflight remains separate.

Local gate and container-argument unit checks: 8/8 passed. Docker engine was Linux x86_64, 24 CPUs and approximately 7.64 GiB RAM; run serially. Official image manifest found for marshmallow-code__marshmallow-1359, but a manifest alone does not establish a completed pull or passing controls.

Windows preflight: fixed dependencies installed, Docker ping true, five selected grading rows match the pinned public projection and private dataset (10 planned controls, 0 executed). Official harness import on Windows failed at POSIX resource. Existing Ubuntu-F WSL has Python 3.14.4, Linux Docker socket and TEA checkout, but no ensurepip; use pinned standalone Linux uv in ignored cache, not system package changes.

## Linux execution and download budget

Use existing Ubuntu-F WSL on this machine; standalone `uv-linux-0.12.11` was obtained from the official PyPI wheel (SHA-256 `2c0d529c347eccaebaeec1be0e2a7a0a7d814128595b2549649060d2f75d0df6`) and its version verified. Commands use explicit literal paths, no shell interpolation or global system changes.

```powershell
wsl.exe -d Ubuntu-F --cd /mnt/f/Dev/Projects/agent-lab/TEA -- env UV_HTTP_TIMEOUT=600 UV_CONCURRENT_DOWNLOADS=1 UV_HTTP_RETRIES=1 UV_CACHE_DIR=/mnt/f/Dev/Projects/agent-lab/TEA/eval-runs/local/cc-r2-prep/scoring/uv-linux-cache UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy /mnt/f/Dev/Projects/agent-lab/TEA/eval-runs/local/cc-r2-prep/scoring/uv-linux-0.12.11 run --no-project --python /usr/bin/python3 --with swebench==4.0.4 --with duckdb==2.0.1 python -B -X utf8 -m evals.control_round2.scoring_calibrate --check-specs
```

After the specs succeed, use the same command with `--execute --case marshmallow-code__marshmallow-1359` instead of `--check-specs`. The current execution scope is only Marshmallow; other four candidates are deferred metadata and must not be pulled or built. Execute requires explicit --case and must not initiate bulk downloads. If the target image is absent, the controller may pull that single official image. Linux dependency installation completed on the corrected single-concurrency retry; 74 packages installed and official 4.0.4 specification generation succeeded. The cache can now be reused with the same command and optional --offline.

Read-only Docker registry manifests measured 2026-12-24 (compressed layer bytes, not unpacked disk):

| Candidate | Compressed bytes |
|---|---:|
| marshmallow-1359 | 988135120 |
| pvlib-python-1072 | 1704403830 |
| pydicom-1256 | 1140211410 |
| astroid-1196 | 977620905 |
| sqlfluff-1625 | 1018771723 |

49 unique layer digests across these image manifests total 3834275039 bytes (3.834 GB). Existing caches may substantially reduce incremental network cost. Do not count an incomplete image pull as a verified environment. Use actual Docker image IDs and the calibration summary to determine readiness.

Actual cached-image isolation smoke test passed twice, including via `scoring_calibrate --smoke-container`. Exact image ID: `sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7`; Docker HostConfig confirms network none, memory 3221225472 bytes, NanoCpus 2000000000, pids 180, zero mounts, cap_drop ALL, not privileged; in-container assertion saw only loopback. Each unique smoke container was cleaned up. This test is unrelated to the five dev task outcomes and uses no grading data.

The controller refuses an already existing control report directory; fresh UTC run folder and distinct baseline/gold run IDs prevent official harness cache reuse. Record version, patch hashes, test/eval-script hashes, and image identity before and after the controls. First Linux dependency installation exited on a network timeout fetching NumPy 2.5.5, after four retries. No grading ran. One retry with 600-second HTTP timeout, one concurrent download and one network retry was started using the same retained cache; do not interpret an installation error as a failed SWE-bench instance.

Linux retry outcome: success (74 installed packages, SWE-bench 4.0.4). The official --check-specs entry point generated all five pinned test specifications without building or executing any image. Marshmallow expects 1 FAIL_TO_PASS and 76 PASS_TO_PASS test cases; other four remain deferred metadata. This is a grader setup result, not calibration. The first official image pull is still pending; 0/2 actual Marshmallow controls executed at this update.
