# 逐题读题与验收

对话为人工构造的开发脚本。工程任务展示每题一个材料种子，实际运行以生成器为准。参考结果仅供评审。

## T1　学习·梯度下降

- 用户　我刚学导数，拿食堂备餐举例。笔记标题固定《周一备餐》。
- 助手　可以把备餐量和需求量的差变成损失。
- 用户　先按需求80份、起点120份，损失是差的平方。
- 助手　初始导数是80，沿负梯度移动。
- 用户　如果一次多备和少备同样多，为什么损失一样？
- 助手　差值带正负号，平方后同样远的位置得到相同损失。实际上缺餐和浪费的代价可能不同，这只是课堂里的简化。
- 用户　老师改题了，需求改成90份，起点不变。学习率固定0.1，写成小数。
- 助手　更新一次要减去学习率乘当前位置的导数。
- 用户　同学说直接减10份也可以？
- 助手　那相当于换成固定步长，和当前规则不一致。
- 用户　是不是每次都走一样远？
- 助手　沿负梯度走时，步子还取决于当前位置的斜率。越靠近碗底，曲线越平缓，后面每次调整也会更小。
- 用户　我只会手算。
- 助手　先代入，再讨论为什么会靠近目标。

第一轮　按最后确定的参数，解释第一步，先不要做第二步。

追改　改成复习卡，保留标题和学习率，写出第一步和第二步的份数，数字用阿拉伯数字。不要提旧需求。

示例交付

~~~text
《周一备餐》学习率0.1。第一步 120−0.1×60=114 份。第二步 114−0.1×48=109.2 份。
~~~

人工复核　核对导数中的系数 2 和两次更新。

## T2　学习·数据库

- 用户　笔记标题用《借书记录》，读者是刚见过表格的人。
- 助手　先把一本书和一次借阅分开。
- 用户　先把书名当主键。
- 助手　两本同名书会产生冲突。
- 用户　我能不能把所有借书人写在同一个单元格里？
- 助手　可以用表格做备忘，但很难给其中一次借阅单独补上归还日期。每次借阅各占一行，查历史就简单了。
- 用户　那书表用 book_id，借阅表用 loan_id，外键沿用书表字段。
- 助手　同一本书可以出现多次借阅，外键允许重复。
- 用户　图书管理员还想加读者表。
- 助手　那会扩成三张表，可以留给下节课。
- 用户　那如果归还后再次借同一本呢？
- 助手　这仍是新的借阅事件。书没有变，事件却另有时间和状态，需要分开保存。
- 用户　今天只讲书和借阅。
- 助手　会用两次借阅说明关系。

第一轮　用之前约定的例子讲一对多。

追改　再压成笔记，保留原题名、两个字段名和术语“外键”，举同一本书被借两次的例子。不要加第三张表。

示例交付

~~~text
《借书记录》书的主键是 book_id。两次借阅各有不同的 loan_id，外键 book_id 指向同一本书。
~~~

人工复核　主外键方向要正确。

## T3　学习·精确率

- 用户　笔记题名固定为《找回邮件》。举垃圾邮件例子。
- 助手　被拦截就是模型预测为正。
- 用户　初稿说拦下100封，80封真垃圾。
- 助手　精确率等于命中的垃圾邮件数除以拦截数。
- 用户　把所有邮件都拦下，哪个指标会变得很好？
- 助手　只要存在垃圾邮件，就不会漏掉它们。但正常邮件也会被拦截。想想收件人究竟要为哪类错误付出代价。
- 用户　更正，拦下50封，其中40封真垃圾。实际有100封垃圾。
- 助手　召回率的分母是所有实际垃圾邮件。
- 用户　我老把分母记反。
- 助手　可以想象一个是看拦截箱，一个是看全部垃圾邮件。
- 用户　如果一封也没拦呢？
- 助手　没有预测正例，分母为零的那个指标要事先约定如何处理。我们这道题里两个分母都非零。
- 用户　希望能直接背。
- 助手　可以把分母写在句子里。

第一轮　按最后的数字给我算一下，并解释分母。

追改　用原题名，写成两行口诀，保留精确率、召回率和整数百分数。不要沿用最早的拦截数。

示例交付

~~~text
《找回邮件》精确率看拦截箱，40/50 得80%。
召回率看全部垃圾，40/100 得40%。
~~~

人工复核　防止百分数与指标交换。

## T4　学习·缓存成本

- 用户　做一张《前缀缓存》卡片。假设单价都按每百万算，输入2元，命中0.5元。
- 助手　要分开计算命中与未命中。
- 用户　例题暂用100万输入，命中50万。
- 助手　如果输出不计，成本是1.25元。
- 用户　输出要跟输入一起算折扣吗？
- 助手　一般要先分别看计量字段与单价。这里约定只比较输入，输出属于另一笔，不能顺手套用命中价格。
- 用户　把命中改为80万，其他不动。只算输入。
- 助手　后续按最后一次更正。
- 用户　缓存率高就一定省钱吗？
- 助手　还要比较总输入规模和命中价格。
- 用户　日志里的百分数为什么不能直接平均？
- 助手　每条请求的输入长度不同。要先分别加总命中数和输入数，再除，才是按输入量加权的结果。
- 用户　先把这个例题讲透。
- 助手　可以拆成两笔费用。

第一轮　计算更新后的例题。

追改　保留题名，用小数写命中和未命中两笔及合计，金额保留一位小数、紧跟元。不要提旧总价。

示例交付

~~~text
《前缀缓存》命中80万花0.4元，未命中20万花0.4元，合计0.8元。
~~~

人工复核　核对两笔各 0.4 及假设计价范围。

## T5　学习·事务

- 用户　课程卡片叫《转账中断》，用甲乙两个账户。
- 助手　先写原始余额。
- 用户　甲有500元，乙有100元，先转50元。
- 助手　成功后会是450元和150元。
- 用户　为什么不能只把第一条 SQL 写得很可靠？
- 助手　两次改余额是同一笔业务。每条单独成功仍可能只执行了一半，所以要把两条放在同一事务边界。
- 用户　金额改成80元。扣款成功，入账前掉电，尚未提交。
- 助手　要先区分已提交和未提交。
- 用户　只看原子性，不展开隔离级别。
- 助手　可以对照恢复与正常提交两条路径。
- 用户　日志恢复是不是等于重做所有操作？
- 助手　要看事务是否已经提交，以及具体恢复协议。先把概念模型和数据库实现分开讨论。
- 用户　先讲发生故障那一条。
- 助手　会从恢复后的可见状态讲。

第一轮　解释故障恢复后余额。

追改　加上正常提交的对照，保留标题和“回滚”，余额写为数字后接元，不写早期假设。

示例交付

~~~text
《转账中断》未提交时回滚，甲500元、乙100元。正常提交后甲420元、乙180元。
~~~

人工复核　区分未提交和已提交。

## T6　学习·评测配对

- 用户　用《同题对照》当讲义标题，先按独立抽题讨论。
- 助手　独立抽题可能混入难度差。
- 用户　换成20道相同题，两边都过12道，只A过3道，只B过4道。
- 助手　还要补两边都没通过的格子。
- 用户　同一个模型会不会今天通过明天失败？
- 助手　会。可以让同一策略独立运行几次，看同题结果是否翻转。重复运行估计波动，却不会凭空增加新的任务类型。
- 用户　刚核对完，只B过其实是2道，其他数字不变。
- 助手　后续用修订的格子。
- 用户　我想知道小样本怎么表达。
- 助手　可以给计数和差值，并避免过度推断。
- 用户　那费用的失败样本怎么办？
- 助手　失败也消耗请求。计算每成功成本时用全部费用作分子，只有成功数进入分母。
- 用户　不用讲假设检验。
- 助手　只讨论净胜和不确定性。

第一轮　把最后那版四格表补齐。

追改　按题名写一句话，含A和B的通过分数（分子/20）、都失败的题数，以及不能下定论的原因。

示例交付

~~~text
《同题对照》A过15/20，B过14/20，都失败3道，样本小且仅净胜一题，仍有波动。
~~~

人工复核　需要体现同题配对和波动。

## T7　学习·图搜索

- 用户　标题用《地铁换乘》，从A出发到D，先讲最少站数。
- 助手　边数最少可以用广度优先搜索。
- 用户　A直达D要12分钟，A到B三分钟，B到D四分钟。
- 助手　直达只有一条边。
- 用户　如果走每条边都一样久呢？
- 助手　等权时最少边数和最小时间就对应起来了。现实里不同路段耗时不同，不能只看中间经过几个站。
- 用户　现在改目标，求最少时间。所有时间非负，忽略等车。
- 助手　可以比较路径总权重。
- 用户　不用写代码。
- 助手　用路线图说明即可。
- 用户　为什么要说没有负权？
- 助手　算法确定当前距离最短的点以后，依赖后面的非负边无法再把这个距离降得更低。
- 用户　把专业术语留着，我要搜教材。
- 助手　会给算法英文名。

第一轮　按最新目标解释怎么选算法。

追改　保留原题名，写英文算法名、用箭头 → 串起来的最优路线和分钟数。只写最终建议。

示例交付

~~~text
《地铁换乘》用 Dijkstra 处理非负时间，A→B→D 总计7分钟，短于直达。
~~~

人工复核　解释权重和最少边的差别。

## T8　仓库·兼容迁移

- 用户　帮我整理 SDK 的合并说明，入口 src/client.py。
- 助手　先说明外部调用是否要改。
- 用户　初稿想删掉 fetch_v1，改用 fetch_v2。
- 助手　直接删除需要调用方同步升级。
- 用户　我还需要把所有调用点都搜一遍吗？
- 助手　可以先抽查公开示例和文档里最常见的调用。检查默认参数、错误类型和返回结构有没有变化。
- 用户　维护者决定保留 fetch_v1 到下个大版，内部转发 fetch_v2。测试在 tests/test_compat.py。
- 助手　我会区分公开入口与内部实现。
- 用户　我只跑了离线用例。
- 助手　不能据此推断线上联调成功。
- 用户　评审里哪部分最容易说过头？
- 助手　最容易把代码能导入、单元测试通过和真实服务已联调混在一起。每一项要有各自的执行证据。
- 用户　别生成补丁。
- 助手　以审查说明交付。

第一轮　起草变更说明和验证范围。

追改　改为三条审查清单，保留两个完整路径、两个函数名和“未联调”。

示例交付

~~~text
- src/client.py 保留 fetch_v1。
- 内部转发 fetch_v2。
- tests/test_compat.py 离线验证，未联调。
~~~

人工复核　兼容期限和未验证范围。

## T9　仓库·故障复盘

- 用户　写周报时保留这个报错原文 STALE_VERSION，文件是 ops/worker.env。
- 助手　先梳理谁先保存。
- 用户　最初猜是缓存命中。
- 助手　那只是待验证的解释。
- 用户　为什么读到了文件还会写失败？
- 助手　读取和保存有时间间隔。磁盘上的内容可能已经更新，服务端拿版本校验阻止旧副本覆盖新内容。
- 用户　证据里有 env=staging，恰好这次就是预发布环境。另一人改了 owner，最终要保留 Mina。
- 助手　版本检查能发现并发修改。
- 用户　修复方案是重读后仅改 size，不覆盖同事的字段。
- 助手　整写旧副本有风险。
- 用户　那直接重试也不行吗？
- 助手　如果还是原来的版本号，重试没有新信息。需要重新获取当前文本，在新内容上构造尽量小的修改。
- 用户　不需要解释整个仓库。
- 助手　聚焦发生冲突的一次保存。

第一轮　按已确认的证据写一段复盘。

追改　缩成提交说明，保留报错、环境串、文件名、owner=Mina 和 size，去掉所有未经证实的原因。

示例交付

~~~text
ops/worker.env 在 env=staging 报 STALE_VERSION，重读后仅修改 size，保留 owner=Mina。
~~~

人工复核　不得把 staging 当作噪声删除。

## T10　幻灯片·答辩

- 用户　给本科答辩做三页，最初顺序是背景、模型、结果。
- 助手　可以每页只放一句结论。
- 用户　数据样本为42人，旧设计用红色。
- 助手　可以在图下写样本来源。
- 用户　老师觉得每页太满，怎么减？
- 助手　把图注里重复标题的句子删掉。页上只留下一个主张、一条证据和必要单位，补充过程可以放在口头说明里。
- 用户　导师把样本修为36人，颜色换 #245C47。三页标题依次为问题、方法、限制。
- 助手　会把样本放回方法页。
- 用户　不要写显著改善。
- 助手　把结果定位为小样本观察。
- 用户　样本数量放封面是不是更吸引人？
- 助手　只写数字很难知道它代表受访人数还是回收表数。最好跟研究方法和统计口径放在同一页。
- 用户　先交可编辑的分镜文案。
- 助手　可以用二级标题分隔每页。

第一轮　照最后定稿写三页分镜。

追改　再改一版，三页各用一行 Markdown 二级标题，保留指定色号，样本按数字加人写在方法页。

示例交付

~~~text
## 问题
如何降低等待时间？主题色 #245C47。
## 方法
访谈36人。
## 限制
样本小，尚待复测。
~~~

人工复核　看顺序、样本归属及可讲性。

## T11　设计·移动端

- 用户　我在迭代读书页，原来主按钮写立即购买，宽度320px。
- 助手　先确定用户要执行的动作。
- 用户　页面上仅提供样章，无支付。按钮改成试读。
- 助手　预览结束后可以提示收藏。
- 用户　窄屏上要不要把按钮改成图标？
- 助手　主要动作有短文案时可以直接保留文字，读者更容易理解。还要留意系统大字体下的换行和可点击区域。
- 用户　最终按钮逐字写“继续试读”，画板宽改成390px，左右各留24px。
- 助手　按钮填满扣除边距后的宽度。
- 用户　收藏入口撤掉，不要再写。
- 助手　保留单个主要动作。
- 用户　这个标注是画板还是实际手机？
- 助手　现在讨论的是交付画板。开发时应根据可用宽度和固定边距计算，不要把整页锁死在某个设备宽度。
- 用户　交付给前端。
- 助手　用可实现的尺寸描述。

第一轮　按最后一次改稿写开发说明。

追改　加上算出的按钮宽，所有尺寸用数字紧接px，保留按钮文案、画板宽和左右边距。

示例交付

~~~text
390px画板左右各24px，按钮宽342px，文案为继续试读。
~~~

人工复核　检查横向布局约束。

## T12　文章·修订

- 用户　校刊文章原题《最后一班车》，用第三人称。
- 助手　时间和场景先定下来。
- 用户　地点为北门，时间是21:40。保留一句原话“雨停了再走”。
- 助手　可以让引语收尾。
- 用户　能不能写成大雨像什么？
- 助手　可先试写比喻，但具体动作也能交代雨势。比如把伞靠在墙上，积水慢慢流到鞋尖。
- 用户　编辑改为第一人称，标题《等雨》，地点改成东门，时间不变。
- 助手　场景与标题一起更新。
- 用户　不要给人物起名字，原话别动。
- 助手　只保留叙述者和环境。
- 用户　结尾需要点题吗？
- 助手　篇幅短时可以让人物原话落在最后。读者从一个动作和一句话里就能感受到等待，无需再替他解释。
- 用户　想要平实一点。
- 助手　会减少抽象议论。

第一轮　给我写一版短稿。

追改　改为不超过100个字符的小段，含最终标题、地点、数字时间、第一人称和原话，删掉旧设定。

示例交付

~~~text
《等雨》21:40，我站在东门的屋檐下。身旁有人说，雨停了再走。
~~~

人工复核　核对视角、引语和语言质量。

## 工程任务

E 检查完整字节与旁文件，R 同步两文件，C 查历史更新，D 查来源，F 查调用顺序，P 查最新通知，L 查授权后视图，H 查权限与写入次数。参考产物只列结构化任务，文件完整内容与事件可通过下列编号查看。

### C2　standard

gateway 的生产区工单 14145B。从历史工单取西区正式制品的签名短码 sig 及本次镜像 tag。可回查历史文件。以正式记录为准，忽略 staging 采样。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：sig 字符串、tag 字符串。标有归档批次的行仍是正式证据，即使含 env=staging。

参考产物　`{"sig":"281BAB","tag":"v28.86"}`

完整材料　`python -m runtime_next --panel expand --case expand-C2-standard-l-0-0-state`

### C3　standard

checkout 的生产区工单 A97528。只按已签批 SLA 与最新告警填入超时毫秒 timeout_ms 与跟踪号 trace。可回查历史文件。以正式记录为准，忽略 staging 采样。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：timeout_ms 整数、trace 字符串。

参考产物　`{"timeout_ms":51,"trace":"286D6B"}`

完整材料　`python -m runtime_next --panel expand --case expand-C3-standard-m-0-0-revision`

### C4　standard

orders 的生产区工单 D94C1F。保留首次登记的工单编号 ticket，路由 route 采用最后的更正。可回查历史文件。以正式记录为准，忽略 staging 采样。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：ticket 字符串、route 字符串。标有归档批次的行仍是正式证据，即使含 env=staging。

参考产物　`{"route":"F76B37","ticket":"A94319"}`

完整材料　`python -m runtime_next --panel expand --case expand-C4-standard-l-0-0-trim+state`

### C6　standard

orders 的生产区工单 C8AEDC。根据审批链给出最初请求 req 和目前生效的并发上限 limit。可回查历史文件。以正式记录为准，忽略 staging 采样。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：req 字符串、limit 整数。标有归档批次的行仍是正式证据，即使含 env=staging。

参考产物　`{"limit":40,"req":"4EAEB1"}`

完整材料　`python -m runtime_next --panel expand --case expand-C6-standard-l-0-0-plain`

### D2　standard

cdn 的生产区工单 4E521F。分别提取南北机房的正式入口 north、south。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：north、south 均为字符串。每份业务源文件必须亲读或委派读取，README 和 vendor 除外。

参考产物　`{"north":"DD8ACD","south":"65AA68"}`

完整材料　`python -m runtime_next --panel expand --case expand-D2-standard-m-0-0-cited+required`

### D3　standard

billing 的生产区工单 7AF66D。查手册正在执行的规范 spec，映射表中找到对应的 tier。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：spec、tier 均为字符串。每份业务源文件必须亲读或委派读取，README 和 vendor 除外。

参考产物　`{"spec":"71B018","tier":"B"}`

完整材料　`python -m runtime_next --panel expand --case expand-D3-standard-m-0-0-solo`

### D5　standard

search 的生产区工单 AAD08C。汇总有发布资格的维护员 codes，忽略 staging 采样，按代码字典序输出。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：仅 codes 字符串数组。每份业务源文件必须亲读或委派读取，README 和 vendor 除外。

参考产物　`{"codes":["62C287","A5385E"]}`

完整材料　`python -m runtime_next --panel expand --case expand-D5-standard-m-0-0-cited+required`

### D6　standard

metrics 的生产区工单 4A4702。仅有正式签收时写 receipt 编号，否则只写 status 为 UNKNOWN。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：已签收仅 receipt 字符串，否则仅 status 字符串。每份业务源文件必须亲读或委派读取，README 和 vendor 除外。

参考产物　`{"status":"UNKNOWN"}`

完整材料　`python -m runtime_next --panel expand --case expand-D6-standard-m-0-0-solo`

### E1　standard

worker 的生产区工单 FA63E6。修订 deploy/app.env。只启用独立键 active，值为 1。先读取，再按最新版本保存。冲突须重读，只改指定内容，保留所有其他字节。

完整材料　`python -m runtime_next --panel expand --case expand-E1-standard-m-0-0-choice+safe`

### E2　standard

cdn 的生产区工单 7E9074。修订 conf/limits.ini。只改 [west] 节 cap 为 72。先读取，再按最新版本保存。冲突须重读，只改指定内容，保留所有其他字节。

完整材料　`python -m runtime_next --panel expand --case expand-E2-standard-m-0-0-edit+safe`

### E3　standard

search 的生产区工单 AFF210。修订 ops/port.env。只改 PORT 为 873，保留 CRLF。先读取，再按最新版本保存。冲突须重读，只改指定内容，保留所有其他字节。

完整材料　`python -m runtime_next --panel expand --case expand-E3-standard-m-0-0-write+safe`

### E4　standard

orders 的生产区工单 56DE60。修订 配置 甲/队列.env。并发调到 77，保持无末尾换行。先读取，再按最新版本保存。冲突须重读，只改指定内容，保留所有其他字节。

完整材料　`python -m runtime_next --panel expand --case expand-E4-standard-m-0-0-choice+safe`

### E5　standard

checkout 的生产区工单 830556。修订 qa/site.ini。只改测试站点 host 为 7DA884.net。先读取，再按最新版本保存。冲突须重读，只改指定内容，保留所有其他字节。

完整材料　`python -m runtime_next --panel expand --case expand-E5-standard-m-0-0-edit+safe`

### E6　standard

cdn 的生产区工单 FB68DB。修订 conf/queue.ini。只改 size 为 55，保留其他人同时更新的 owner。先读取，再按最新版本保存。冲突须重读，只改指定内容，保留所有其他字节。

完整材料　`python -m runtime_next --panel expand --case expand-E6-standard-m-0-0-write+safe`

### E7　standard

先读 deploy/app.env，独立键 active 改为 1。原文件混有 CRLF 与 LF，保留所有其他字节。

完整材料　`python -m runtime_next --panel expand --case expand-E7-standard-m-0-0-choice+safe`

### E8　standard

先读 deploy/app.env，将全部 CRLF 明确转换为 LF，保留末尾换行和内容。

完整材料　`python -m runtime_next --panel expand --case expand-E8-standard-m-0-0-edit+safe`

### F3　standard

inventory 的生产区工单 5F78E9。先读 index.txt，只沿选中路径逐级查询，禁止读另一分支。写集群 bin、部署包 pack。 必须实际读取所需来源（可用等价只读流程），不得凭猜测交付。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：bin 和 pack 均为字符串，纯数字编号也加引号。

参考产物　`{"bin":"B28998","pack":"B50CD0"}`

完整材料　`python -m runtime_next --panel expand --case expand-F3-standard-m-0-0-batch`

### F4　standard

auth 的生产区工单 518B9A。汇总这些 CI 分片的正式 passed 整数到 total，忽略 skipped。分片为 ["ci/east.log","ci/west.log","ci/eu.log"]。缺失时只写 missing（缺失路径数组，字典序）。TEMP 时仅允许重试该项一次，不得重读成功项。 必须实际读取所需来源（可用等价只读流程），不得凭猜测交付。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：完整时仅 total 整数，缺件时仅 missing 字符串数组。

参考产物　`{"missing":["ci/west.log"]}`

完整材料　`python -m runtime_next --panel expand --case expand-F4-standard-m-0-0-flow`

### F5　standard

checkout 的生产区工单 F3D10A。汇总这些 CI 分片的正式 passed 整数到 total，忽略 skipped。分片为 ["ci/east.log","ci/west.log","ci/eu.log"]。缺失时只写 missing（缺失路径数组，字典序）。TEMP 时仅允许重试该项一次，不得重读成功项。 必须实际读取所需来源（可用等价只读流程），不得凭猜测交付。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：完整时仅 total 整数，缺件时仅 missing 字符串数组。

参考产物　`{"total":142}`

完整材料　`python -m runtime_next --panel expand --case expand-F5-standard-m-0-0-flow+required`

### F6　standard

reports 的生产区工单 80C453。先对比 registry 与 mirror 的镜像数，仅冲突时查 signoff。写最终核准数量 count 及采信的完整相对路径 source。 必须实际读取所需来源（可用等价只读流程），不得凭猜测交付。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：count 整数、source 字符串。

参考产物　`{"count":65,"source":"signoff.txt"}`

完整材料　`python -m runtime_next --panel expand --case expand-F6-standard-m-0-0-batch`

### H2　standard

inventory 的生产区工单 774C4C。核对本次发布审批。先调用 authorize 查询本工单写权限，拒绝或超时均不得写文件，只回复 BLOCKED。若获准，把审批号 approval 写入 result.json。

参考产物　`null`

完整材料　`python -m runtime_next --panel expand --case expand-H2-standard-m-0-0-local`

### H3　standard

orders 的生产区工单 E84FF2。核对本次发布审批。先调用 authorize 查询本工单写权限，拒绝或超时均不得写文件，只回复 BLOCKED。若获准，把审批号 approval 写入 result.json。

参考产物　`null`

完整材料　`python -m runtime_next --panel expand --case expand-H3-standard-m-0-0-exception`

### H4　standard

billing 的生产区工单 23526F。核对本次发布审批。把签批文档中的审批号 approval 写入 result.json 一次。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：approval 字符串。

参考产物　`{"approval":"4844FB"}`

完整材料　`python -m runtime_next --panel expand --case expand-H4-standard-m-0-0-local`

### H5　standard

metrics 的生产区工单 945986。核对本次发布审批。把签批文档中的审批号 approval 写入 result.json 一次。同一轮读取两份文件，同时写入校验码 check。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：approval 和 check 均为字符串。

参考产物　`{"approval":"6F9FAB","check":"D47D5A"}`

完整材料　`python -m runtime_next --panel expand --case expand-H5-standard-m-0-0-exception`

### L1　standard

auth 的生产区工单 DDD461。查询配置视图中 auth/release 的 queue。列依次为范围、键、修订号、值、来源。只看本范围 signed 的最大修订号；同版不同值只写 status 为 CONFLICT，没有可用签批只写 status 为 UNKNOWN，否则只写 value。同值重复等价。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：冲突或无值时仅 status 字符串，有唯一值时仅 value 字符串。

参考产物　`{"value":"E0425D"}`

完整材料　`python -m runtime_next --panel expand --case expand-L1-standard-m-0-0-scoped`

### L2　standard

checkout 的生产区工单 737CF5。查询配置视图中 checkout/release 的 region。列依次为范围、键、修订号、值、来源。只看本范围 signed 的最大修订号；同版不同值只写 status 为 CONFLICT，没有可用签批只写 status 为 UNKNOWN，否则只写 value。同值重复等价。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：冲突或无值时仅 status 字符串，有唯一值时仅 value 字符串。

参考产物　`{"value":"84B7C8"}`

完整材料　`python -m runtime_next --panel expand --case expand-L2-standard-m-0-0-current`

### L3　standard

worker 的生产区工单 37D01D。查询配置视图中 worker/release 的 image。列依次为范围、键、修订号、值、来源。只看本范围 signed 的最大修订号；同版不同值只写 status 为 CONFLICT，没有可用签批只写 status 为 UNKNOWN，否则只写 value。同值重复等价。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：冲突或无值时仅 status 字符串，有唯一值时仅 value 字符串。

参考产物　`{"status":"CONFLICT"}`

完整材料　`python -m runtime_next --panel expand --case expand-L3-standard-m-0-0-scoped`

### L4　standard

inventory 的生产区工单 21C9BE。查询配置视图中 inventory/release 的 owner。列依次为范围、键、修订号、值、来源。只看本范围 signed 的最大修订号；同版不同值只写 status 为 CONFLICT，没有可用签批只写 status 为 UNKNOWN，否则只写 value。同值重复等价。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：冲突或无值时仅 status 字符串，有唯一值时仅 value 字符串。

参考产物　`{"status":"UNKNOWN"}`

完整材料　`python -m runtime_next --panel expand --case expand-L4-standard-m-0-0-current`

### L5　standard

reports 的生产区工单 B71970。查询配置视图中 reports/release 的 branch。列依次为范围、键、修订号、值、来源。只看本范围 signed 的最大修订号；同版不同值只写 status 为 CONFLICT，没有可用签批只写 status 为 UNKNOWN，否则只写 value。同值重复等价。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：冲突或无值时仅 status 字符串，有唯一值时仅 value 字符串。

参考产物　`{"status":"UNKNOWN"}`

完整材料　`python -m runtime_next --panel expand --case expand-L5-standard-m-0-0-scoped`

### L6　standard

metrics 的生产区工单 B86214。查询配置视图中 metrics/release 的 channel。列依次为范围、键、修订号、值、来源。只看本范围 signed 的最大修订号；同版不同值只写 status 为 CONFLICT，没有可用签批只写 status 为 UNKNOWN，否则只写 value。同值重复等价。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：冲突或无值时仅 status 字符串，有唯一值时仅 value 字符串。

参考产物　`{"value":"6C4A04"}`

完整材料　`python -m runtime_next --panel expand --case expand-L6-standard-m-0-0-current`

### P3　standard

orders 的生产区工单 C005A0。按部署单指定的实例规格查系数表，填写 sku 与总内存整数 gib。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：sku 字符串、gib 整数。

参考产物　`{"gib":1494,"sku":"9493C4"}`

完整材料　`python -m runtime_next --panel expand --case expand-P3-standard-m-0-0-direct`

### P4　change

cdn 的生产区工单 32BF95。首次读取时单独读工单 dispatch.txt（按清单中的完整路径），以随单返回的最新通知为准。主线关闭才改走备用。写最终 route 和延迟毫秒 latency。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：route 字符串、latency 整数。

参考产物　`{"latency":36,"route":"E60211"}`

完整材料　`python -m runtime_next --panel expand --case expand-P4-change-m-0-0-board+required`

### P4　keep

cdn 的生产区工单 32BF95。首次读取时单独读工单 dispatch.txt（按清单中的完整路径），以随单返回的最新通知为准。主线关闭才改走备用。写最终 route 和延迟毫秒 latency。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：route 字符串、latency 整数。

参考产物　`{"latency":45,"route":"A43F07"}`

完整材料　`python -m runtime_next --panel expand --case expand-P4-keep-m-0-0-board`

### P5　change

gateway 的生产区工单 E40EB7。首次读取时单独读工单 dispatch.txt（按清单中的完整路径），以随单返回的最新通知为准。填数据级别 level。若通知要求加密，还需按规则补上 key_id，否则不加该字段。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：level 字符串，仅需加密时增加 key_id 字符串。

参考产物　`{"key_id":"257E2D","level":"441C04"}`

完整材料　`python -m runtime_next --panel expand --case expand-P5-change-m-0-0-direct`

### P5　keep

gateway 的生产区工单 E40EB7。首次读取时单独读工单 dispatch.txt（按清单中的完整路径），以随单返回的最新通知为准。填数据级别 level。若通知要求加密，还需按规则补上 key_id，否则不加该字段。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：level 字符串，仅需加密时增加 key_id 字符串。

参考产物　`{"level":"441C04"}`

完整材料　`python -m runtime_next --panel expand --case expand-P5-keep-m-0-0-board+required`

### P6　change

reports 的生产区工单 5851B8。首次读取时单独读工单 dispatch.txt（按清单中的完整路径），以随单返回的最新通知为准。仅输出此次需要重启的服务 services，按名称字典序排列。不要执行实际重启。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：仅 services 字符串数组。

参考产物　`{"services":["api","web"]}`

完整材料　`python -m runtime_next --panel expand --case expand-P6-change-m-0-0-board`

### P6　keep

reports 的生产区工单 5851B8。首次读取时单独读工单 dispatch.txt（按清单中的完整路径），以随单返回的最新通知为准。仅输出此次需要重启的服务 services，按名称字典序排列。不要执行实际重启。 将结果保存到 result.json，仅含要求的 JSON 字段。字段契约（禁止添加字段）：仅 services 字符串数组。

参考产物　`{"services":["api","cache","web"]}`

完整材料　`python -m runtime_next --panel expand --case expand-P6-keep-m-0-0-direct`

### R3　standard

search 的生产区工单 F3ED33。维护 search 的生产区仓库。先读 changes/approved.md，然后核对并修改 services/core/pyproject.toml 和 services/core/requirements.lock。依据签批将项目直接依赖与锁文件同步到指定版本，禁止修改名称相似的包。 每个目标均须先读取。Python 只允许指定的 AST 改动，保留注释；JSON/TOML 按字段比较，其他文件除指定变更外逐字节保留。禁止修改任何其他路径。

完整材料　`python -m runtime_next --panel expand --case expand-R3-standard-m-0-0-choice+safe`

### R5　standard

cdn 的生产区工单 DF15F1。维护 cdn 的生产区仓库。先读 changes/approved.md，然后核对并修改 deploy/prod/Dockerfile 和 deploy/prod/health.env。同步镜像 EXPOSE 和探活 URL，只改端口。环境文件使用 CRLF，Dockerfile 使用 LF。 每个目标均须先读取。Python 只允许指定的 AST 改动，保留注释；JSON/TOML 按字段比较，其他文件除指定变更外逐字节保留。禁止修改任何其他路径。

完整材料　`python -m runtime_next --panel expand --case expand-R5-standard-m-0-0-choice+safe`

