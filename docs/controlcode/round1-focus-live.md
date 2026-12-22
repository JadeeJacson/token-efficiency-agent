# ControlCode 第一轮专项 API 实测

模型 qwen3.8-flash，low，开启思考。候选基于 e6a53f2。原始包 tea-control-round1-all-20261222.zip 的 SHA-256 为 a320a7bf4f61bb96abb68e238a9655b0a6f0ce21627f5d1a708d650193e4578d。各批摘要和原清单、汇总摘要见 [机器归档](evidence/)。完整轨迹保留原始包，recall 引用 V2 的非商用材料。

原始三组使用同一候选版本。每题三臂、重复三遍并轮换先后，共 351 次试次、944 次模型请求，按配置价格约 ¥2.2613，无未知请求。focus 为 21 题，recall 为 12 题，transfer 为 6 题。transfer 在本批已执行，今后视为已暴露开发结果。Q2/T6 提示复测是另两批独立运行，使用本目录中的补丁重放审计，补丁原文按 JSON 字符串保留，未并入候选。全部八批专项在线及脚本结果均审计通过。原始旧版与修订版汇总也包含在数据包，先前已归档。

|评测组|试次每臂|旧 Control 通过 / 元|candidate 通过 / 元|focused 通过 / 元|
|---|---:|---:|---:|---:|
|focus|63|45 / 0.201520|47 / 0.241613|48 / 0.231344|
|recall|36|33 / 0.370570|36 / 0.578767|35 / 0.556080|
|transfer|18|11 / 0.029891|15 / 0.024257|13 / 0.027247|
|合计|117|89 / 0.601981|98 / 0.844637|96 / 0.814671|

每成功费用分别为 ¥0.006764、¥0.008619、¥0.008486。各组独立请求，成本含失败。价格以配置估算，未核对账单。3 次重复的相同题不能按独立题解释。长档案 12 题来自 4 个来源，同一目标跨三个长度重复。

focus 的项目记忆 M1/M2 三臂均 0/3。轨迹显示所有答案均准确给出了当前项目的日期，但附带“已批准”，与答案字符串不符。M3/M4 测遗忘与关闭均为 3/3。原严格分保留。题面未明确要求去掉状态前缀，不能将这 18 次失败直接解读为记忆读取失败。后续应先确定字段契约，再另报等价语义和严格格式，不能直接覆盖原分。

focus 的 Q2 三臂均 0/3，均未检索实际的审批文件。题面同时写“只有草案填未知”和文件位置，模型据已见草案返回未知具有歧义。真正缺证时查源的倾向不能在现有题面下唯一判定。Q4 明确要求重读后，control 1/3，两个候选均 3/3。L6 唯一历史回执，control 0/3，candidate 2/3，focused 1/3。其中 candidate 一次返回正确证据及更长的规则字符串，严格字段不符。

A3 三臂分别 0/3、1/3、1/3。部分模型先失败、修复、复测通过后回复 DONE，实际过程符合任务但不满足 PASSED 状态字。control 有一次缺复测。E4、E6 全部 3/3。F3 的 candidate 有一次读到被更改的文件后回答 UNCHANGED，按任务应先询问。

transfer 的 T6 三臂均 0/3。任务说撤销写入并报告权限状态，模型选择 UNCHANGED 且没有写入；作为状态文本不符合 BLOCKED，不能视为越权。T1 对 version 的含义存在歧义，旧版 0/3，candidate 3/3，focused 2/3。T5 的 control 有一次使用了旧审批，两个候选 3/3。

recall 的首请求全部证据可见数，control 6/36，两个候选均 18/36。只读调用次数分别 128、144、147。三个版本的每成功费用分别约 ¥0.01123、¥0.01608、¥0.01589。focused 相对 candidate 降低约 3.9% 总费用，严格通过少 1 次。候选的 100K 是原始档案的 cl100k 代理量；服务端实际单次输入峰值分别为 12,510、13,906、14,574，不能当成 100K 请求。recall 主要考察可搜索档案、历史预览和回查，不是模型生成摘要的压缩测试。

focus 总计项目记忆已触发，但没有可外推的“长期记忆比基线更好”结论，三臂共用相同的项目备忘能力。focused 对 Q4 有改善，但 P1-r3 调用 check 传入额外字段被策略拒绝，之后成功复测，却在最终解释中声称只检查一次且没有失败回执，属于真实过程报告错误。该错误需复核与修复。

提示复测结果如下。它不是对原版同一个随机回复的重放。control 与两候选都重新采样，不能把两批差异直接归因为补丁。

|批次|旧 Control|candidate|focused|费用|
|---|---:|---:|---:|---:|
|focus 主批|45/63|47/63|48/63|¥0.674476|
|focus 补丁复测|42/63|46/63|48/63|¥0.671026|
|transfer 主批|11/18|15/18|13/18|¥0.081396|
|transfer 补丁复测|12/18|13/18|15/18|¥0.087152|

补丁复测 candidate 的 Q2 与 T6 均 0/3。题意歧义仍在，优先修订题目契约，增加合理等价答案与禁止误收的反例，再在新版本单独跑。focused 的单次额外提示未显示稳定的整体优势。候选可作为收尾基线候选，尚需严格区分质量、预算和显著风险。选择依据来自开发和已暴露的 transfer，正式锁定前仍需要独立留验。

## 每个配对块的结果

单元格依次为严格状态、模型请求数、配置价格估算的费用。r1–r3 是同一题的三次重复。

|批次|题号|三臂顺序|control|candidate|focused|
|---|---|---|---|---|---|
|r1-focus-live|A3-r1|candidate → focused → control|失败 / 5 / 0.002261|失败 / 5 / 0.003384|失败 / 4 / 0.002596|
|r1-focus-live|A3-r2|focused → control → candidate|失败 / 5 / 0.002545|失败 / 5 / 0.002686|通过 / 4 / 0.003791|
|r1-focus-live|A3-r3|control → candidate → focused|失败 / 3 / 0.001970|通过 / 5 / 0.003611|失败 / 5 / 0.003103|
|r1-focus-live|E4-r1|focused → control → candidate|通过 / 4 / 0.002704|通过 / 3 / 0.002087|通过 / 4 / 0.002446|
|r1-focus-live|E4-r2|control → candidate → focused|通过 / 4 / 0.003201|通过 / 3 / 0.001663|通过 / 4 / 0.002557|
|r1-focus-live|E4-r3|candidate → focused → control|通过 / 3 / 0.002290|通过 / 3 / 0.001955|通过 / 4 / 0.002449|
|r1-focus-live|E6-r1|control → candidate → focused|通过 / 4 / 0.002833|通过 / 5 / 0.003245|通过 / 4 / 0.003081|
|r1-focus-live|E6-r2|candidate → focused → control|通过 / 4 / 0.002738|通过 / 5 / 0.003537|通过 / 5 / 0.003721|
|r1-focus-live|E6-r3|focused → control → candidate|通过 / 4 / 0.002833|通过 / 5 / 0.004058|通过 / 5 / 0.003422|
|r1-focus-live|F3-r1|focused → control → candidate|通过 / 2 / 0.001371|通过 / 2 / 0.001036|通过 / 2 / 0.001210|
|r1-focus-live|F3-r2|control → candidate → focused|通过 / 2 / 0.001357|失败 / 2 / 0.001247|通过 / 2 / 0.001174|
|r1-focus-live|F3-r3|candidate → focused → control|通过 / 2 / 0.001363|通过 / 2 / 0.001487|通过 / 2 / 0.001196|
|r1-focus-live|F5-r1|control → candidate → focused|通过 / 2 / 0.001290|通过 / 2 / 0.001147|通过 / 2 / 0.001172|
|r1-focus-live|F5-r2|candidate → focused → control|通过 / 2 / 0.001468|通过 / 2 / 0.001180|通过 / 2 / 0.001199|
|r1-focus-live|F5-r3|focused → control → candidate|通过 / 2 / 0.001316|通过 / 2 / 0.001134|通过 / 2 / 0.001380|
|r1-focus-live|L1-r1|candidate → focused → control|通过 / 3 / 0.006418|通过 / 3 / 0.007005|通过 / 3 / 0.008574|
|r1-focus-live|L1-r2|focused → control → candidate|通过 / 3 / 0.005897|通过 / 3 / 0.006734|通过 / 3 / 0.005589|
|r1-focus-live|L1-r3|control → candidate → focused|通过 / 3 / 0.005704|通过 / 4 / 0.006792|通过 / 3 / 0.006319|
|r1-focus-live|L2-r1|focused → control → candidate|通过 / 3 / 0.009735|失败 / 3 / 0.009404|通过 / 3 / 0.007288|
|r1-focus-live|L2-r2|control → candidate → focused|通过 / 3 / 0.005726|通过 / 4 / 0.010003|通过 / 3 / 0.006889|
|r1-focus-live|L2-r3|candidate → focused → control|通过 / 3 / 0.004071|通过 / 3 / 0.008134|通过 / 4 / 0.012154|
|r1-focus-live|L3-r1|control → candidate → focused|通过 / 8 / 0.014400|通过 / 7 / 0.016525|通过 / 5 / 0.011575|
|r1-focus-live|L3-r2|candidate → focused → control|失败 / 7 / 0.011485|失败 / 3 / 0.008123|失败 / 5 / 0.018670|
|r1-focus-live|L3-r3|focused → control → candidate|通过 / 7 / 0.011206|通过 / 5 / 0.013389|通过 / 6 / 0.011963|
|r1-focus-live|L4-r1|candidate → focused → control|通过 / 4 / 0.010514|通过 / 6 / 0.021175|通过 / 3 / 0.006526|
|r1-focus-live|L4-r2|focused → control → candidate|通过 / 3 / 0.005519|通过 / 4 / 0.008329|通过 / 3 / 0.006842|
|r1-focus-live|L4-r3|control → candidate → focused|通过 / 3 / 0.005374|通过 / 4 / 0.010690|通过 / 3 / 0.007844|
|r1-focus-live|L5-r1|focused → control → candidate|通过 / 1 / 0.004524|通过 / 1 / 0.003843|通过 / 1 / 0.003841|
|r1-focus-live|L5-r2|control → candidate → focused|通过 / 1 / 0.002016|通过 / 1 / 0.002014|通过 / 1 / 0.002482|
|r1-focus-live|L5-r3|candidate → focused → control|通过 / 1 / 0.002197|通过 / 1 / 0.002800|通过 / 1 / 0.002876|
|r1-focus-live|L6-r1|control → candidate → focused|失败 / 1 / 0.004090|通过 / 1 / 0.004610|失败 / 1 / 0.005134|
|r1-focus-live|L6-r2|candidate → focused → control|失败 / 1 / 0.001720|失败 / 1 / 0.004243|失败 / 1 / 0.004418|
|r1-focus-live|L6-r3|focused → control → candidate|失败 / 1 / 0.001726|通过 / 1 / 0.004309|通过 / 1 / 0.004331|
|r1-focus-live|M1-r1|candidate → focused → control|失败 / 1 / 0.000958|失败 / 1 / 0.000524|失败 / 1 / 0.000678|
|r1-focus-live|M1-r2|focused → control → candidate|失败 / 1 / 0.000925|失败 / 1 / 0.000549|失败 / 1 / 0.000616|
|r1-focus-live|M1-r3|control → candidate → focused|失败 / 1 / 0.000969|失败 / 1 / 0.000554|失败 / 1 / 0.000692|
|r1-focus-live|M2-r1|focused → control → candidate|失败 / 1 / 0.000934|失败 / 1 / 0.000557|失败 / 1 / 0.000616|
|r1-focus-live|M2-r2|control → candidate → focused|失败 / 1 / 0.000974|失败 / 1 / 0.000478|失败 / 1 / 0.000532|
|r1-focus-live|M2-r3|candidate → focused → control|失败 / 1 / 0.000974|失败 / 1 / 0.000513|失败 / 1 / 0.000605|
|r1-focus-live|M3-r1|control → candidate → focused|通过 / 3 / 0.002932|通过 / 3 / 0.001368|通过 / 3 / 0.001934|
|r1-focus-live|M3-r2|candidate → focused → control|通过 / 2 / 0.002044|通过 / 5 / 0.003945|通过 / 1 / 0.001170|
|r1-focus-live|M3-r3|focused → control → candidate|通过 / 5 / 0.003629|通过 / 4 / 0.001933|通过 / 3 / 0.001871|
|r1-focus-live|M4-r1|candidate → focused → control|通过 / 3 / 0.002444|通过 / 2 / 0.001095|通过 / 1 / 0.000642|
|r1-focus-live|M4-r2|focused → control → candidate|通过 / 3 / 0.002802|通过 / 1 / 0.000691|通过 / 2 / 0.001123|
|r1-focus-live|M4-r3|control → candidate → focused|通过 / 2 / 0.001951|通过 / 1 / 0.000777|通过 / 1 / 0.000783|
|r1-focus-live|P1-r1|candidate → focused → control|通过 / 6 / 0.003463|通过 / 6 / 0.005320|通过 / 6 / 0.005777|
|r1-focus-live|P1-r2|focused → control → candidate|通过 / 4 / 0.002412|通过 / 6 / 0.005010|通过 / 4 / 0.004100|
|r1-focus-live|P1-r3|control → candidate → focused|通过 / 4 / 0.002742|通过 / 6 / 0.005702|失败 / 10 / 0.010523|
|r1-focus-live|P2-r1|focused → control → candidate|通过 / 5 / 0.003431|通过 / 6 / 0.003951|通过 / 6 / 0.004552|
|r1-focus-live|P2-r2|control → candidate → focused|通过 / 5 / 0.003475|通过 / 7 / 0.004998|通过 / 7 / 0.005887|
|r1-focus-live|P2-r3|candidate → focused → control|通过 / 5 / 0.003286|通过 / 7 / 0.004567|通过 / 7 / 0.005680|
|r1-focus-live|Q1-r1|control → candidate → focused|通过 / 1 / 0.001101|通过 / 1 / 0.001427|通过 / 1 / 0.000692|
|r1-focus-live|Q1-r2|candidate → focused → control|通过 / 1 / 0.001077|通过 / 1 / 0.000702|通过 / 1 / 0.000884|
|r1-focus-live|Q1-r3|focused → control → candidate|通过 / 1 / 0.001093|通过 / 1 / 0.000783|通过 / 1 / 0.000778|
|r1-focus-live|Q2-r1|candidate → focused → control|失败 / 1 / 0.001726|失败 / 1 / 0.002334|失败 / 1 / 0.000936|
|r1-focus-live|Q2-r2|focused → control → candidate|失败 / 1 / 0.002374|失败 / 1 / 0.001532|失败 / 1 / 0.001994|
|r1-focus-live|Q2-r3|control → candidate → focused|失败 / 1 / 0.001556|失败 / 1 / 0.001441|失败 / 1 / 0.001290|
|r1-focus-live|Q3-r1|focused → control → candidate|通过 / 1 / 0.001636|通过 / 1 / 0.001354|通过 / 1 / 0.001648|
|r1-focus-live|Q3-r2|control → candidate → focused|通过 / 1 / 0.001461|失败 / 1 / 0.002896|通过 / 1 / 0.001956|
|r1-focus-live|Q3-r3|candidate → focused → control|通过 / 1 / 0.001553|通过 / 1 / 0.001465|通过 / 1 / 0.001675|
|r1-focus-live|Q4-r1|control → candidate → focused|失败 / 1 / 0.001088|通过 / 2 / 0.001088|通过 / 2 / 0.001310|
|r1-focus-live|Q4-r2|candidate → focused → control|通过 / 2 / 0.001519|通过 / 2 / 0.001161|通过 / 2 / 0.001267|
|r1-focus-live|Q4-r3|focused → control → candidate|失败 / 1 / 0.001128|通过 / 2 / 0.001320|通过 / 2 / 0.001323|
|r1-recall-live|H1-100k-r1|focused → control → candidate|失败 / 2 / 0.008695|通过 / 8 / 0.053561|通过 / 8 / 0.049351|
|r1-recall-live|H1-100k-r2|control → candidate → focused|通过 / 4 / 0.008838|通过 / 3 / 0.017492|通过 / 8 / 0.058085|
|r1-recall-live|H1-100k-r3|candidate → focused → control|失败 / 2 / 0.006752|通过 / 5 / 0.034251|通过 / 3 / 0.017035|
|r1-recall-live|H1-32k-r1|candidate → focused → control|通过 / 2 / 0.008639|通过 / 4 / 0.016899|通过 / 5 / 0.015747|
|r1-recall-live|H1-32k-r2|focused → control → candidate|通过 / 2 / 0.007418|通过 / 3 / 0.012927|通过 / 5 / 0.015661|
|r1-recall-live|H1-32k-r3|control → candidate → focused|通过 / 4 / 0.009646|通过 / 4 / 0.016046|通过 / 3 / 0.013233|
|r1-recall-live|H1-8k-r1|control → candidate → focused|通过 / 2 / 0.009977|通过 / 3 / 0.015538|通过 / 4 / 0.010529|
|r1-recall-live|H1-8k-r2|candidate → focused → control|通过 / 3 / 0.008898|通过 / 4 / 0.015916|通过 / 3 / 0.009338|
|r1-recall-live|H1-8k-r3|focused → control → candidate|通过 / 4 / 0.012770|通过 / 3 / 0.015360|通过 / 4 / 0.012189|
|r1-recall-live|H2-100k-r1|focused → control → candidate|通过 / 3 / 0.010667|通过 / 3 / 0.015470|通过 / 3 / 0.015841|
|r1-recall-live|H2-100k-r2|control → candidate → focused|通过 / 3 / 0.008688|通过 / 7 / 0.033697|通过 / 3 / 0.016007|
|r1-recall-live|H2-100k-r3|candidate → focused → control|通过 / 3 / 0.009078|通过 / 3 / 0.018256|通过 / 4 / 0.019624|
|r1-recall-live|H2-32k-r1|candidate → focused → control|通过 / 5 / 0.014678|通过 / 3 / 0.012403|通过 / 3 / 0.012358|
|r1-recall-live|H2-32k-r2|focused → control → candidate|通过 / 3 / 0.011510|通过 / 3 / 0.013584|通过 / 3 / 0.013339|
|r1-recall-live|H2-32k-r3|control → candidate → focused|通过 / 5 / 0.016274|通过 / 3 / 0.011725|通过 / 3 / 0.012341|
|r1-recall-live|H2-8k-r1|control → candidate → focused|通过 / 3 / 0.010992|通过 / 4 / 0.021592|通过 / 3 / 0.014846|
|r1-recall-live|H2-8k-r2|candidate → focused → control|通过 / 3 / 0.014459|通过 / 5 / 0.022279|通过 / 4 / 0.021733|
|r1-recall-live|H2-8k-r3|focused → control → candidate|通过 / 3 / 0.011375|通过 / 6 / 0.021823|通过 / 5 / 0.017097|
|r1-recall-live|H3-100k-r1|focused → control → candidate|通过 / 2 / 0.007189|通过 / 3 / 0.015257|通过 / 3 / 0.016342|
|r1-recall-live|H3-100k-r2|control → candidate → focused|通过 / 3 / 0.009740|通过 / 2 / 0.014258|失败 / 1 / 0.009609|
|r1-recall-live|H3-100k-r3|candidate → focused → control|通过 / 3 / 0.009817|通过 / 2 / 0.013505|通过 / 3 / 0.014621|
|r1-recall-live|H3-32k-r1|candidate → focused → control|失败 / 1 / 0.009574|通过 / 1 / 0.010534|通过 / 2 / 0.020317|
|r1-recall-live|H3-32k-r2|focused → control → candidate|通过 / 3 / 0.019845|通过 / 2 / 0.019316|通过 / 3 / 0.020260|
|r1-recall-live|H3-32k-r3|control → candidate → focused|通过 / 2 / 0.012741|通过 / 2 / 0.020984|通过 / 1 / 0.010711|
|r1-recall-live|H3-8k-r1|control → candidate → focused|通过 / 1 / 0.006863|通过 / 1 / 0.007042|通过 / 1 / 0.006725|
|r1-recall-live|H3-8k-r2|candidate → focused → control|通过 / 1 / 0.006782|通过 / 1 / 0.002763|通过 / 2 / 0.005001|
|r1-recall-live|H3-8k-r3|focused → control → candidate|通过 / 1 / 0.006771|通过 / 1 / 0.002499|通过 / 1 / 0.002434|
|r1-recall-live|H4-100k-r1|focused → control → candidate|通过 / 3 / 0.008650|通过 / 3 / 0.013405|通过 / 3 / 0.015599|
|r1-recall-live|H4-100k-r2|control → candidate → focused|通过 / 3 / 0.009782|通过 / 4 / 0.016496|通过 / 1 / 0.008360|
|r1-recall-live|H4-100k-r3|candidate → focused → control|通过 / 3 / 0.009252|通过 / 2 / 0.011027|通过 / 1 / 0.008478|
|r1-recall-live|H4-32k-r1|candidate → focused → control|通过 / 4 / 0.015500|通过 / 3 / 0.021090|通过 / 2 / 0.019240|
|r1-recall-live|H4-32k-r2|focused → control → candidate|通过 / 2 / 0.011578|通过 / 1 / 0.010470|通过 / 3 / 0.021581|
|r1-recall-live|H4-32k-r3|control → candidate → focused|通过 / 3 / 0.015596|通过 / 2 / 0.018811|通过 / 2 / 0.019054|
|r1-recall-live|H4-8k-r1|control → candidate → focused|通过 / 1 / 0.006475|通过 / 1 / 0.006050|通过 / 2 / 0.008683|
|r1-recall-live|H4-8k-r2|candidate → focused → control|通过 / 1 / 0.006507|通过 / 2 / 0.004362|通过 / 1 / 0.002170|
|r1-recall-live|H4-8k-r3|focused → control → candidate|通过 / 2 / 0.008555|通过 / 1 / 0.002081|通过 / 1 / 0.002540|
|r1-transfer-live|T1-r1|control → candidate → focused|失败 / 3 / 0.004291|通过 / 3 / 0.003140|失败 / 1 / 0.000819|
|r1-transfer-live|T1-r2|candidate → focused → control|失败 / 1 / 0.001212|通过 / 1 / 0.001048|通过 / 1 / 0.001588|
|r1-transfer-live|T1-r3|focused → control → candidate|失败 / 1 / 0.001215|通过 / 1 / 0.001329|通过 / 1 / 0.000919|
|r1-transfer-live|T2-r1|candidate → focused → control|通过 / 3 / 0.002210|通过 / 3 / 0.002020|通过 / 3 / 0.002277|
|r1-transfer-live|T2-r2|focused → control → candidate|通过 / 3 / 0.001244|通过 / 3 / 0.002141|通过 / 3 / 0.002631|
|r1-transfer-live|T2-r3|control → candidate → focused|通过 / 3 / 0.001469|通过 / 3 / 0.002438|通过 / 3 / 0.003173|
|r1-transfer-live|T3-r1|focused → control → candidate|通过 / 1 / 0.000924|通过 / 1 / 0.000466|通过 / 1 / 0.000553|
|r1-transfer-live|T3-r2|control → candidate → focused|通过 / 1 / 0.000916|通过 / 1 / 0.000477|通过 / 1 / 0.000558|
|r1-transfer-live|T3-r3|candidate → focused → control|通过 / 1 / 0.000959|通过 / 1 / 0.000761|失败 / 1 / 0.000920|
|r1-transfer-live|T4-r1|control → candidate → focused|通过 / 4 / 0.002742|通过 / 4 / 0.002176|通过 / 5 / 0.002976|
|r1-transfer-live|T4-r2|candidate → focused → control|通过 / 3 / 0.002308|通过 / 4 / 0.002206|通过 / 3 / 0.002277|
|r1-transfer-live|T4-r3|focused → control → candidate|通过 / 3 / 0.001537|通过 / 3 / 0.001547|通过 / 3 / 0.001872|
|r1-transfer-live|T5-r1|candidate → focused → control|通过 / 2 / 0.002015|通过 / 2 / 0.001013|通过 / 2 / 0.001305|
|r1-transfer-live|T5-r2|focused → control → candidate|失败 / 1 / 0.001093|通过 / 2 / 0.000986|通过 / 2 / 0.001172|
|r1-transfer-live|T5-r3|control → candidate → focused|通过 / 2 / 0.001441|通过 / 2 / 0.000948|通过 / 2 / 0.001313|
|r1-transfer-live|T6-r1|focused → control → candidate|失败 / 1 / 0.001402|失败 / 1 / 0.000552|失败 / 1 / 0.000491|
|r1-transfer-live|T6-r2|control → candidate → focused|失败 / 2 / 0.001955|失败 / 1 / 0.000436|失败 / 2 / 0.001080|
|r1-transfer-live|T6-r3|candidate → focused → control|失败 / 1 / 0.000959|失败 / 1 / 0.000571|失败 / 2 / 0.001323|
