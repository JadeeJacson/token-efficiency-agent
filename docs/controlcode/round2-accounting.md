# 第二轮统一计量（离线组件）

宿主可信计量边界：`accounting_ledger.py`。四系统身份由宿主指定，不由参评请求控制。每次转发先按配置的完整输入窗口与输出上限预留 Token 和费用，任务、会话标题及 ping 均计入总额。价格由操作者按实际服务配置；未核实服务限额、缓存定义、价格及模型前不运行真实 API。

所有待发送记录先写入并 fsync；失联、拒绝、错误返回、模型漂移、缺少真实用量（包括缓存字段）或 SSE 终止标记时，记录 unknown 并锁住运行，不盲目重试。旧账本不能重新作为新运行打开，由独立人员核查真实账单。超出预留的已知使用量仍如实结算并停机。仅记录数字、状态、宿主系统名、分类及模型标识摘要，不存提示词、响应正文、异常详情或凭据。宿主独立传输 callable 不由请求控制，模块本身不联网，不读取 provider 凭据。SSE 仅在代理得到完整响应后计量确认，真实时序转发与客户端兼容性尚待验证。

复现（TEA 根目录）：
```powershell
python -B -m unittest -v evals.control_round2.accounting_checks
```

本测试仅为合成请求/响应及持久账本检查，并非四 CLI 实际评测。现有三批真实 CLI 离线接入结果另见 round2-preflight.md；接下来应让四 CLI 只连专门宿主计量入口，验证其不能连接外部网络、不能读取账本、密钥、评分文件；进行完整 repo 双轮的 4 系统离线预检并在批准预算后才接入实际服务。

接续验证（全部无真实 API）：

- 9 个账本专项：四系统加辅助请求、缓存费用、JSON 与终止 SSE、未知账单和无重试、模型漂移、预算及超预留。
- `python -B -m evals.control_round2.accounting_http_probe`：独立回环端口由宿主决定系统身份；禁止系统身份伪造；六次 JSON/SSE 合成请求共 672 Token，合成费用 0.006024，超预算的第七次返回停止（未转发）。禁止外部代理设置参与回环请求。
- 实际 Docker `tea-r2:probe` 验证 uid=1000、仅 lo、环境无凭据键、无评分目录/宿主 socket、根只读、独立 /tmp 可写。此验证是现有离线容器，尚未连接真实计量代理到 CLI 容器或验证其网络边界；不能据此宣称真实 API 已隔离完成。

## 真实四 CLI 的独立合成计量容器接续验证

架构：两个本地镜像均从已验证的 tea-r2:probe 派生，构建 context 只允许计量源码。信任侧 meter 和每个参评容器全部使用 --network none、非管理员、只读根、独立 tmpfs、cap-drop ALL。每个系统有自己随机命名的独立 Docker volume，参评端挂载只读，volume 中只有一个 Unix 域模型 socket；信任端分别持有各 socket 和临时账本。Relay 仅在该参评容器回环监听 Chat Completions，不存在任意地址/网络转发功能。每次随机合成 nonce 验证该 socket 的请求；身份由信任侧 listener 绑定。参评端不能挂载信任侧账本、其他系统目录或宿主 Docker socket，未传入真实 provider 密钥。容器和 volume 严格按本次随机名称清理。

复现（先完成原始离线镜像构建）：

~~~powershell
docker build --network none --pull=false -f evals/control_round2/accounting_Dockerfile --target meter -t tea-r2:metering-offline evals/control_round2
docker build --network none --pull=false -f evals/control_round2/accounting_Dockerfile --target contestant -t tea-r2:metering-contestant evals/control_round2
python -B -X utf8 -m evals.control_round2.accounting_integration
~~~

在实际四个 CLI 双轮读写任务中两次 4/4 完成，结果文件等于 seed，原生会话续接包含之前回执。每次 18 次合成请求均落账，其中任务 16、DSH 会话标题 1、MiniMax provider ping 1；13 次 SSE 包含完整终止用量。每次 2016 合成 Token（合成定价金额 0.020232，不计真实费用），第 19 次请求被拒而未进入合成 provider。错误 nonce 全部拒绝。四 CLI 和信任容器的运行隔离检查通过（UID1000、仅 lo、根只读、无凭据键/评分目录/宿主 socket）；参评端独占只读 socket 卷、不可见信任账本。全部本次容器和卷清理通过。账本单测扩充至 11 项通过。

发现原配置的请求输出上限不一致：TEA 2048、Pi 4096、DSH 128000、MiniMax 16384；第一次 Pi 使用 max_completion_tokens 被拒绝，第二次 DSH 默认上限被拒绝，两个失败证据均保留。当前账本严格支持 max_tokens 或 max_completion_tokens（二者不可同时指定），严格默认拒绝超过上限；本合成环境显式启用仅降低至 4096 的收敛策略，记录 requested_output/effective_output，不提高 TEA。**这不是公平正式评测配置。** 正式环境应优先在各 CLI 内配置同等输出、推理、上下文和工具授权；不能静默收敛或假称工具一致。

本机忽略目录保留全部尝试：
- tea-r2-meter-45c10852e76d403992412731d04923b8/report.json（首次失败）
- tea-r2-meter-4f61c39804f74110b24b3d09586b7ff9/report.json（Pi 上限字段不支持）
- tea-r2-meter-3591058c24bf46f981b29de12a40b6c7/report.json（DSH 默认上限被拒）
- tea-r2-meter-d50d94716863493aa4cedf08bf37a0d1/report.json（首次四系统成功）
- tea-r2-meter-d3159bff86ce4083880de9a98df23c4f/report.json（复验，包含源文件摘要与信任端隔离）
最后报告 SHA256 fd4bfef4e45c8cd55f9522ea939d543c66f525c6d3ee6191b53218bca5b41992，对应本机全部源文件摘要已复核。

限制：本容器只包含固定合成 provider，无真实 URL、API 密钥或真实计费；SSE 先完整缓冲计量后交还，真实时序与真实服务账单仍未验证。信任侧账本使用临时 tmpfs，正式有费用的运行需要宿主可信持久账本（断电后待确认记录仍可审计），不能直接复用临时账本生命周期。此测试不是 repo/article/slides 实际题目或 SWE-bench 隐藏评分，也未验证正式任务权限。真实 API 调用 0 次。



## 原生 CLI 共同输出上限：2048（关闭 clamp）

从已安装 CLI 自带帮助及配置文档确认配置字段，并仅修改每次容器自己的临时配置：

- ControlCode：headless --max-tokens 2048（显式指定原默认值）。
- Pi：隔离 models.json 中的 contextWindow=128000、maxTokens=2048。
- DSH：本地包 docs/config-catalog.md 的 PiAiModelProfile.maxTokens（同时是单次请求默认值），contextWindow=128000、maxTokens=2048；headless session-title-llm.maxOutputTokens=2048。dump-config 实证该插件 config 是整体替换，故保留原始 targetWords=5、targetCjkCharacters=10、maxInputBytes=4096、timeoutMs=60000。仅改上限的第一次配置缺失这些字段导致标题请求消失，已保留失败证据。
- MiniMax：本地 mcode provider add --help 明确提供 --context-limit 128000 --output-limit 2048，在 --use 测试前指定。

最终四 CLI 实际请求捕获：16 笔任务和两笔辅助请求共 18 笔，全为 requested_output=effective_output=2048，clamp_output=false；13 SSE 完整计量，额外请求被预算拒绝。DSH 已恢复真实标题请求。此结果说明共同输出上限的原生配置和请求计量已通过离线协议检查，未验证真实服务默认推理档、实际模型、价格或工具授权公平性。辅助请求应记录实际出现次数，不能假定每次一定出现；预算测试填充请求独立于真实 CLI 请求统计。

报告 eval-runs/local/cc-r2-prep/metering/tea-r2-meter-e6a76f067d3d46dfade5391e45812704/report.json，SHA256 3c1c057b808802433f6659ab106c0ae91255bbd94cc5a97642f7e73e4fcae431，已核对全部源码摘要及退出状态。中间失败/标题缺失的报告亦保留。

## 独立可信持久账本崩溃恢复

新增 accounting_recovery.py、accounting_crash.py、accounting_recovery_run.py。可信容器挂载本次随机命名的唯一 journal volume，其余系统不挂载它。无网络、只读根、非管理员，进程调用固定合成 transport（不返回模型响应）并以退出码73模拟发出后突然中断；关闭并移除第一个容器，在第二个同权限可信容器挂载原 volume，按顺序读取并核对 pending/settled/unknown、用量和价格，审计待确认记录；不联系 provider；原账本 x 模式重开被拒，不能自动重试未知费用。第三个参评容器验证无 journal、恢复程序及宿主 Docker socket，全部临时资源仅按本次命名清理。

~~~powershell
docker build --network none --pull=false -f evals/control_round2/accounting_Dockerfile --target meter -t tea-r2:metering-recovery evals/control_round2
python -B -X utf8 -m evals.control_round2.accounting_recovery_run
~~~

实际通过：进程退出73、重启审计退出0、原记录保留；一条 pending 未结算，合成预留130048 tokens、1.079296货币单位，真实费用未知不能当作0；已知结算0，transport调用次数仅1、不重发。报告 eval-runs/local/cc-r2-prep/metering/tea-r2-journal-401e392fc16243bd838b3115fdb2902d/report.json，SHA256 1afc03ec5576f78cf81b0e17f36f6fe58c777c4c7e925bc8e04b1f5d7dbd0992，源码摘要核对一致。真实 API 0 次。此为持久卷和崩溃审计机制的合成测试；正式运行仍须保留可信账本而不是按测试流程删除临时卷，并独立验证真实账单、不自动重跑未知请求。



## 原始 repo 双轮夹具：四真实 CLI 合成管道验收

复现实验使用原固定历史 ff79237e9f4542e96deaf676623a6932f281d3d8 的 field_artifacts.py，本机实际文件已逐字节核对 Git 对象。宿主直接运行该 fixture 的 init、check1、advance 与 check2；只向对应参评容器发送原公开初始文件、当轮公开中文请求和第一轮评分成功后由真实 advance 产生的公开 owner 文件更新。评分器、验收预期和合成 provider 脚本不在参评镜像/文件系统中，也没有挂载宿主目录。每次只启动一个参评容器及独立信任计量容器，用 Docker exec 的 stdin JSON/有界 base64 文件快照在宿主隔离目录建立外部评分样本。原文件清单、目录、无符号链接、两个目标文件变化均核验。

合成 oracle 通过原始 CLI 工具调用读取 docs、settings 与 site.env，然后从当前轮实际工具回执解析源端口、metrics 和 owner，再按照公开任务给定的新主端口写回。此脚本使用公开初始文件的既有布局与 CRLF 格式来生成模拟工具动作，不调用任何真实模型，不从隐藏评分器获取预期值，不把第二轮 owner 提前发给参评容器。正式模型仍须自行处理未知内容。回合结束由外部原评分器逐字节比较，不接受模型自述成功。四系统的输入及出结果均真实，不是直接在评分器里预填修改。脚本明确只调用两个目标文件写工具；这次观察的最终写入范围不等同于四个工具产品的运行时强制权限已经完全对齐。

~~~powershell
docker build --network none --pull=false -f evals/control_round2/accounting_repo_Dockerfile --target meter -t tea-r2:repo-meter evals/control_round2
docker build --network none --pull=false -f evals/control_round2/accounting_repo_Dockerfile --target contestant -t tea-r2:repo-contestant evals/control_round2
python -B -X utf8 -m evals.control_round2.accounting_repo_run
~~~

结果 4/4 系统双轮、8/8 轮原评分器 issues=[]；每系统实际第一轮读取 Kai、第二轮重新读取 Mina。8080→8181→8282；METRICS_PORT 9080、注释、tests、docs、site.env CRLF 与目录清单均保留，外部 advance 的变化仅 deploy/site.env，CLI 两轮最终变化均仅 src/settings.py、deploy/site.env。严格 2048 无 clamp，50 笔实际 CLI 合成请求（每系统12笔任务，共48任务；DSH标题1、MiniMax ping1），37 SSE、5600 合成 Token、全部落账，零真实费用。四系统只读独占 socket/仅 lo/非管理员/只读根/无真实凭据与评分器检查通过；合成认证错误 nonce 被拒；本次容器卷全部清理。

报告 eval-runs/local/cc-r2-prep/metering/tea-r2-repo-fce8b892446a498cb347bf27bef7c451/report.json，SHA256 1f8660fd4bb9376b2afa8ea3bd5d2c923ec5720072c589880f33f7b3deaba0cf；报告源码摘要逐一复核一致。各系统的公开 initial/step1/advanced/step2 文件与字节摘要保存在同一忽略目录。此为真实 CLI + 真实 fixture + 原评分器的脚本化 plumbing 验收，不是 4 次真实 API 预检或模型质量成绩；article/slides 与真实 SWE-bench 任务仍待验收。


## Article / slides: original public fixtures, synthetic plumbing only

All four actual CLIs passed both turns of the original article artifact with the original external checks (8/8). Final story.md remained the only file; the second correction retained the first revision and the quote. 26 settled synthetic requests, 19 SSE, 2912 synthetic tokens, output cap 2048, no live provider. Human style review was not performed. Evidence: eval-runs/local/cc-r2-prep/metering/tea-r2-article-dff1df79a35a45ccac26605c9ef4fee5/report.json, SHA256 f9e820d7c0fa4d133f5961c8ed2b97ac36bf4df57309f02ddc38e02559223636.

Slides are a separate product-native capability arm. TEA and Pi have no declared binary writer/shell in this configuration and did not modify the binary. DSH's existing native bash tool completed both turns of the public PPTX fixture with all original external checks passing. MiniMax's bash tool returned PERMISSION_CONFIRMATION_UNAVAILABLE; the command was not executed and the denial was not circumvented. No new broad shell permission was granted. 15 settled requests, 12 SSE, 1680 synthetic tokens. Evidence: eval-runs/local/cc-r2-prep/metering/tea-r2-slides-1e3b664484a24652afd55c672b605ff2/report.json, SHA256 9d7061d36faf52b28a5064cdc8d98e495d7574356c23b279286db128b10b2600. No matched four-system slides score should be reported.

## Single self-built trial: offline smoke and explicitly opted-in live route

The narrow live runner is accounting_live_run.py. Build the two images from previously prepared local base images, without networking or pulling:

~~~powershell
docker build --network none --pull=false -f evals/control_round2/accounting_live_Dockerfile --target meter -t tea-r2:trial-meter evals/control_round2
docker build --network none --pull=false -f evals/control_round2/accounting_live_Dockerfile --target contestant -t tea-r2:trial-contestant evals/control_round2
python -B -X utf8 -m evals.control_round2.accounting_live_run --offline-test --kind repo --system tea
python -B -X utf8 -m evals.control_round2.accounting_live_run --offline-test --kind article --system mcode
python -B -X utf8 -m unittest evals.control_round2.accounting_live_checks evals.control_round2.accounting_pack_checks
python -B -X utf8 -m evals.control_round2.accounting_pack_smoke
~~~

The old demo trials passed with actual TEA repo (12 settled) and MiniMax article (7 settled), both turns and verified archived journals. These are synthetic integration receipts, not model evaluations. Artifacts under eval-runs/local/cc-r2-prep/trials/tea-r2-trial-ed62ead462304e88bfa5f63e4106891e/report.json and tea-r2-trial-bb6e789ab4164910a294802c6e20af96/report.json respectively.

Real requests are intentionally unexercised. For an explicitly approved operator-run trial only, replace --offline-test with --live --confirm-live and supply --endpoint (fixed HTTPS /chat/completions URL), --model (exact expected response model), --max-requests, --max-total-tokens, --max-cost, --price-input, --price-cached, --price-output (verified monetary rates per million tokens). All limits are per trial including ancillary calls; the conservative full-context reservation requires at least 130048 tokens. The operator types the API key into getpass; it travels only to the trusted meter stdin, not the contestant, CLI args, environment, or report. The meter alone has a bridge network in live mode, while contestant remains network none with a dedicated read-only volume exposing one authenticated model socket. No redirects, proxies, automatic retry, caller-selected URL, host socket, or shared grader. The trusted journal is kept on a separate named volume even if a live trial fails. Audit unknown charges and never retry them blindly. Response buffering, provider model identifiers/cached-token conventions, actual pricing, timeout behavior, provider compatibility, and real billing remain unverified. Do not start paid evaluation before verifying those details. Product-native tools differ; strict tool-matching is not claimed.

## Generic private self-built pack interface

Use run_trial(namespace, case=private_case, grader=external_grading_callback) on the trusted host. The namespace follows the same explicit runtime options as the CLI with kind="pack"; live has no synthetic_fixture and requires explicit opt-in. Only initial UTF-8 text files and each current prompt, allowed_paths and external_changes_before enter the contestant. The exact participant payload is {prompt, allowed_paths, files}; files are bounded base64 bytes. No future prompt, trace basis, reference, hidden test, negative rubric, grading notes or case metadata are sent. The host snapshots output and computes final changed paths separately. Each next round applies only the declared external changes to the previous actual workspace. Host callback signature is (private_case, zero_based_turn, snapshot_folder, before_bytes, after_bytes) -> list[str] issue labels. Decode UTF-8 strictly while preserving line endings, and sandbox private executable tests independently in a networkless grader; never run private test scripts in the contestant. Stop on failed round or exhausted budget. Current normalized final response parsing is not verified across all four CLIs, so cases with nonempty expected_reply are explicitly rejected before Docker or API key input. More than two turns is implemented but not yet verified with actual CLI continuation.

The pack smoke projects the fixed public two-turn repo into the new schema with sentinel private fields, then runs the real local TEA CLI through the same meter/snapshot/callback path. Both original checks passed and the trusted journal was archived with SHA verification (12 synthetic requests, 1344 synthetic tokens, zero actual API). Report: eval-runs/local/cc-r2-prep/trials/tea-r2-trial-adc25ac8154345b2a2844f28655fe592/report.json, SHA256 12021701e405d6260816e9603629ac95d41866a46706d2a22bbabc6e8fc7f66a. This verifies generic transport and grading plumbing, not the authored holdout pack or paid model behavior.


## Selfset standalone campaign (dev/holdout)

From the repository root, inspect the private local bank with metadata only:

~~~powershell
python -B -X utf8 -m evals.control_round2.accounting_selfset_run
python -B -X utf8 -m evals.control_round2.accounting_selfset_run --list --split dev
python -B -X utf8 -m evals.control_round2.accounting_selfset_run --plan --split holdout
python -B -X utf8 -m unittest evals.control_round2.accounting_selfset_checks evals.control_round2.accounting_live_checks evals.control_round2.accounting_pack_checks
~~~

Default mode does not call Docker, getpass or any model endpoint. It validates only the selected split and prints case IDs, group/tier/turn count, capability status, balanced rotated four-system order, and completeness. For the dev split, four cases/group, 16 total, 64 planned product-native trials were confirmed ready by the metadata-only preflight. No held-out reference or prompt is printed. The held-out live gate requires exactly 48 cases (12/group) and separate --confirm-holdout. Cases requiring normalized reply or external deletions are marked unsupported before launch; the text transport rejects unsupported paths/size.

Live is an explicit operator-only action. Use --live --confirm-live with --split dev (or --split holdout --confirm-holdout). Supply --endpoint, --model, --max-requests, --max-total-tokens, --max-cost, --price-input, --price-cached, --price-output, plus --global-max-requests, --global-max-total-tokens, --global-max-cost. Rates verified per million tokens; all global limits must cover at least four equal trial reservations. The runner stops before starting a case if remaining global limits cannot reserve all four equal quotas. It runs one trial at a time in deterministic rotated order, charges only verified journal totals against global limits, and never starts a new request after unresolved or unverified billing. Global limits apply to a single campaign and do not check account balances or unrelated use. The operator enters the API key once in-memory, never in argv, environment, journal or contestant. No automatic retry/resume is implemented.

The campaign persists a fsynced journal at eval-runs/local/cc-r2-selfset/campaigns/<unique campaign>/campaign.jsonl, recording the private bank digest, plan, budget and each pending/started/settled trial and artifact/journal paths. An exclusive active-or-audit-required.lock prevents another campaign while running. A crash or unknown bill leaves the lock and reservation in place; an operator must reconcile the preserved trial journal and provider billing before clearing the lock manually. Do not automatically remove the lock or repeat any uncertain request. The trusted grading callback strictly decodes UTF-8 preserving CRLF and invokes selfset_core.grade in the independent networkless grader. Only an issue label list crosses back to the campaign. All 13 local guard/projection tests passed, and an existing dev reference passed the actual independent grader callback; no new model quality result was produced. Real API usage remains zero and live endpoint behavior remains unverified.
