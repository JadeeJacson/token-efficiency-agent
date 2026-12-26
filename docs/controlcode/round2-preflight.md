# ControlCode 第二轮 · 四系统预检环境

[第一轮结项](round1-release.md) · [阶段计划](ControlCode-Release-Plan-20261222.md) · [离线入口](../../evals/control_round2/__main__.py) · [协议检查](../../evals/control_round2/probe.py)

本目录目前只做接入检查。运行真实 CLI，模型服务在每个容器内部按固定脚本返回 OpenAI Chat Completions 响应，支持普通 JSON 和流式响应。**脚本结果只说明通信和文件操作能否跑通。** 计量值为测试常量，不纳入正式成本或任务通过率。

## 2026-12-24 离线检查

同一镜像连续三批通过。三批的请求构成相同，四个系统的输入文件、输出文件摘要一致，全部通过原生会话续接。旧版 repo、article、slides 三个评分器自检通过。真实预检为 0/32，未调用付费模型。[三批摘要与指纹](evidence/round2-preflight.json)

|系统|会话续接|每批任务请求|另计请求|首个任务请求声明的工具数|
|---|---|---:|---|---:|
|ControlCode RC1|--resume|4|无|4|
|Pi 1.11.0|--session|4|无|2|
|DeepSeek Harness 0.3.0-rc.4|--session-id|4|生成标题 1 次|23|
|MiniMax Code 0.9.2|--continue|4|配置提供方的 ping 1 次|17|

每批实际收到 18 次本地请求。其中 16 次属于任务链，另外两次均已保留。标题生成属于会话开销，ping 是每次全新初始化时选用提供方的连接检查。正式测量应记录其实际发生次数，不能假定每题固定发生。脚本没有授予额外能力，工具数只代表请求声明，未验证每种工具均可用。

Pi 仅打开读写工具，MiniMax 使用 --no-ptc 暴露直接读写接口，DeepSeek 使用独立 headless 配置，ControlCode 显式选择 direct 但未注入隐藏目标。这些配置用于对齐读写链路。正式协议仍需决定工具边界、续接方式和授权策略。生产服务端还需独立验证模型、推理参数和账单。

## 复现

从 TEA 根目录运行。需要 Linux x86-64 Docker 引擎、Python、pip 和项目依赖 httpx。首次构建会联网获取依赖，运行检查不联网，不需要模型密钥。不要向检查容器传入本机登录目录或配置。

基础镜像按摘要固定。使用 Node 24.24.0 与 Python 3.13。外部 CLI 为 [Pi](https://pi.dev/) 1.11.0、[DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness/blob/master/apps/cli/README.md) 0.3.0-rc.4、[MiniMax Code](https://github.com/MiniMax-AI/minimax-code/blob/main/README.md) 0.9.2。Windows 桌面版 dsh.cmd 依赖 Electron，单独保留。容器使用 npm 版 headless 入口。

宿主机根据 package-lock.json 校验包的 SHA-512，缓存至忽略目录，Docker 在断网步骤中进行 npm ci。Python wheel 按 wheels.txt 中的 SHA-256 校验。构建上下文采用白名单，排除个人配置、旧日志和评分数据。

~~~powershell
python -m evals.control_round2 --build
python -m evals.control_round2
python -m evals.control_round2 --system tea
~~~

第一条构建后运行，第二条直接使用已建镜像，第三条只运行指定系统。每次写入独立的 `eval-runs/local/cc-r2-prep/probes/<UTC批次>/`。查看 summary.json 的镜像 ID 和结果，随后按系统检查请求顺序、工具名、续接证据、文件摘要与退出状态。改动代码后需重新构建。

- 每个系统单独创建容器，根文件系统只读，使用普通用户，禁用外部网络，不挂载宿主目录或 Docker 套接字。临时目录上限 512 MiB、内存 2 GiB、2 CPU、180 个进程。单次 CLI 45 秒，单容器 160 秒。这些值仅用于小型连通检查。
- 第一轮从 seed.txt 读取标记，第二轮不重复提供内容，要求通过原生会话继续并创建 result.txt。服务端仅在第二轮请求中仍有先前工具回执时给出正确的写入参数。检查原文件与输出字节、文件清单、两轮请求顺序、实际模型 ID、工具回执以及终止标记。
- 脚本内使用固定占位值。每响应模拟输入 100、输出 12 Token。只有脚本指定的链路可用于这项测试。真实运行中模型是否遵循任务、CLI 是否准确上报收费、是否有额外辅助请求，均待独立校验。
- 同一镜像包含四个 CLI，方便比较接入。正式运行还需将计量与评分留在被测环境外，按任务限制文件和命令权限，隔离用户状态，核实实际模型与可用工具。离线容器不能直接接外部模型。

## 预检材料

~~~powershell
uv run --no-project --with duckdb==2.0.1 python -m evals.control_round2.prepare
python -B -X utf8 -m unittest discover -v -s eval-runs/local/cc-r2-prep/fixtures -p field_artifacts_checks.py
~~~

第一条从仓库历史 `ff79237e9f4542e96deaf676623a6932f281d3d8` 取回三项旧夹具和导出桥，下载 [SWE-bench Lite 开发集](https://huggingface.co/datasets/princeton-nlp/SWE-bench_Lite/tree/6ec7bb89b9342f664a54a6e0a6ea6501d3437cc2/data) 并核对校验和。第二条使用安装了 python-pptx 的 Python 检查旧评分器。仅执行评分器自检，不启动参评 Agent。

材料保存在 `eval-runs/local/cc-r2-prep/`。原始 dev.parquet 含参考答案，必须留给评分端。dev-public.json 仅含 23 个开发实例的 ID、仓库、起始提交与题面，覆盖 6 个仓库。分发时按题提取，不能把整个目录挂载给 Agent。未下载正式 test 集。

## 进入真实预检前

按原提议，5 道公开开发题加 repo、article、slides 三个两轮夹具，四系统各一次，共 32 次，不进入排名。已按公开题面选出 5 个不同仓库的候选实例；仍需逐题验证测试环境，尚未冻结正式预检。见 [候选面板与启动门槛](round2-live-preflight-plan.md)。建议先用 repo 夹具核对四方的实际授权、两轮续接、轮间 owner 变化、CRLF、目录清单和计量。如果接入失败，先保留完整失败记录再决定重跑。

1. 选择开发题，固定镜像和提交。独立检查初始状态与参考补丁，按 [SWE-bench 评分流程](https://www.swebench.com/SWE-bench/guides/evaluation/) 验证测试环境。CLI 镜像不包含公开任务的仓库依赖。
2. 只从公开任务提取约束，四方输入信息对齐。RC1 的显式来源、交付参数不能依据隐藏验收答案填写。当前 ControlCode 的单题入口移除了 Bash，二进制 PPT 与真实仓库测试支持仍需单列验证。记录各系统实际工具和权限差异。
3. 确认服务、模型和推理设置，建立外部请求账本，记录实际返回模型、缓存、辅助请求、重试、结束原因和费用。先确认每题与全局的请求、Token、金额和时限。缺账、隔离失效、隐藏答案进入上下文时暂停。无有效账单时单位成功费用留空。

## 候选面板本地核验（2026-12-24 接续）

候选清单读取固定 SHA-256 的公开 dev 投影；通过严格字段和起始提交检查。默认只列候选元数据，使用 --case 输出单题公开数据，不读评分答案。

~~~powershell
python -B -X utf8 -m evals.control_round2.panel
python -B -X utf8 -m unittest -v evals.control_round2.test_panel
~~~

5 项候选面板检查通过；仅说明选择及分发协议，真实预检仍为 0/32。

## 最新执行范围（2026-12-24）

用户仅保留首个 Marshmallow 官方评分镜像，另外四个候选延期。自建集 16 开发题 + 48 冻结留验题已完成独立评分验证（非实际模型成绩），优先按 [自建评测入口](round2-selfset.md) 运行；真实 API 仍为零，统一计量的真实上游兼容性待小规模预检。
