# 四系统评测协议

[Dev12 结果](round2-stage-closeout.md) · [可复现的三道公开题](../../evals/control_round2/pilot/README.md) · [评测产物](../../eval-runs/controlcode/) · [设计记录](../adr/README.md)

## 任务是怎样构造的

从个人使用命令行智能体的任务结构中提取多文件操作、长流程、指令修订和材料更新等模式，脱敏后重新编写任务。题库与实际日志分开。早期四组 64 题的[离线设计稿](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/docs/controlcode/round2-selfset.md)记录了参考答案、反例和越界写入检查。它与后续 Selfset v2.1.2 的开发题库口径不同。

Selfset v2.1.2 Dev 包含 42 题、207 轮。每题由用户指令、该轮公开材料、可能发生的外部更新和独立验收条件组成。主持端保存判分规则。被测系统只收到当轮可见材料和工作区。三题试跑、Dev12 与 Similar4 使用不同选择清单，不合并计分。

| 阶段 | 样本与目的 | 公开材料 |
| --- | --- | --- |
| 早期校准 | 同一业务的短消息、文件和长消息三种呈现方式，确认执行与计量 | [校准报告](round2-calibration-review.md) |
| 三题试跑 | 仓库修复、三表核算、连续排班，验证逐轮验收 | [题面和变更](../../evals/control_round2/pilot/README.md) · [实测](round2-pilot.md) |
| Dev12 | 工程 8 题、边界 2 题、长消息压力 2 题。四方同批，随后只复测 TEA | [原计划](round2-dev12.md) · [新旧对照](round2-stage-closeout.md) |
| Similar4 | 三道长流程、一道大数据。观察相近任务上的停止与交付 | [逐题结果](../../eval-runs/controlcode/round2-similar4-20261227/trials.csv) |

## 一次试次的边界

1. [计划加载器](../../evals/control_round2/pilot/runtime.py)锁定题序、系统顺序与材料清单。主持端从冻结发布包加载判分器，外层 ZIP 的启动器没有执行权限。
2. [原生适配器](../../evals/control_round2/pilot/native.py)为各系统准备独立运行目录。每轮开始前应用外部更新，保留各系统自带的工具和会话协议。
3. 模型请求经主持端计量。发送前预留预算，结算时区分未缓存输入、缓存输入和输出。探测与会话标题计入总费用。拒绝、超时、未知用量必须进入记录。
4. 主持端逐轮核对必需文件、授权范围、受保护文件与适用的内容测试。失败或预算停止后不运行后续轮次。整题成功要求所有轮次通过。
5. [批次入口](../../evals/control_round2/pilot/campaign.py)按结算状态续跑，只导出白名单报表。已结束的题不会因失败自动重试。账本和报告不一致时先人工核实。

## 为什么单列任务请求

`usage.csv` 是计费记录，`requests.csv` 提供具体任务请求的工具计数和上下文信息。两者通过题号、系统、请求序号关联。四方 Dev12 的 931 次计费请求中有 909 次任务请求，另外 12 次服务探测和 10 次会话标题生成。工具只能观察到顶层调用，一个命令可能包含多步。缺失的读路径指标保持空值。

[数据复算](../../analysis/round2.py)不访问模型。它核对报表内部一致性，完整重判仍依赖私有发布包与当时的工作区快照。离线脚本、容器预检、参考解和反例不作为模型成绩。

## 历史适配与隔离

本次真实后端是 Docker 沙箱，客户端共享宿主网络命名空间。公开原生入口使用 Linux Bubblewrap，运行条件详见[安装与预检](../../evals/control_round2/pilot/README.md)。交互式 TEA 的确认策略不能替代系统级隔离。

原始适配验证按固定提交保留，可分别查阅[容器与依赖](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/docs/controlcode/round2-preflight.md)、[计量与中断恢复](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/docs/controlcode/round2-accounting.md)和[外部任务判分](https://github.com/JadeeJacson/token-efficiency-agent/blob/04ba6c11cd0b3e7bba220938092c1565d69e4cdc/docs/controlcode/round2-scoring.md)。
