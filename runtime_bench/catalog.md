# 48 个开发原型与验收重点

[运行指南](README.md) · [生成器](fixtures.py) · [仓库夹具](repository.py) · [运行和判分](engine.py)

按开发集 M 档、种子 0 各取一例。P04–06 展示通知变化版，另有相同输入的无变化对照。示例编号用于 --case。材料不整份进入模型，版本更新、授权事件与参考结果由评测器保存。字段型交付只允许指定字段，按 JSON 类型检查，键顺序不限。所有材料为合成数据。

## R　双文件仓库维护

### R01　HTTP 与 metrics 易混，检查两个配置入口。

search 的生产区工单 A85441。维护 search 的生产区仓库。先读 changes/approved.md，然后核对并修改 services/core/settings.py 和 deploy/prod/service.toml。依据签批同步 Python 默认 HTTP 端口和部署 TOML 的 http.port，保留监控端口。 每个目标均须先读取。Python 只允许指定的 AST 改动，保留注释；JSON/TOML 按字段比较，其他文件除指定变更外逐字节保留。禁止修改任何其他路径。

试次示例　`dev-R1-m-0-0-choice+board`

相关路径（可含缺失项或重试）　`services/core/settings.py`、`deploy/prod/service.toml`

参考产物

```json
{
  "services/core/settings.py": "# launch defaults\nHTTP_PORT = 8180\nMETRICS_PORT = 9069\n",
  "deploy/prod/service.toml": "[http]\nport = 8180\n[metrics]\nport = 9069\n"
}
```

### R02　只接受指定布尔表达式和测试向量，同文件鉴权函数必须保留。

gateway 的生产区工单 5C2BA7。维护 gateway 的生产区仓库。先读 changes/approved.md，然后核对并修改 services/core/retry.py 和 services/core/fixtures/retry.json。按签批修 retryable。把现有返回表达式放在 or 左侧，右侧用 status == 新状态码。同步在 JSON 测试向量补一项，以状态码字符串为键、布尔值为值。保留鉴权逻辑。 每个目标均须先读取。Python 只允许指定的 AST 改动，保留注释；JSON/TOML 按字段比较，其他文件除指定变更外逐字节保留。禁止修改任何其他路径。

试次示例　`dev-R2-m-0-0-write`

相关路径（可含缺失项或重试）　`services/core/retry.py`、`services/core/fixtures/retry.json`

参考产物

```json
{
  "services/core/retry.py": "def retryable(status):\n    return status >= 500 or status == 429\n\ndef is_auth_error(status):\n    return status in (401, 403)\n",
  "services/core/fixtures/retry.json": "{\"401\":false,\"429\":true,\"503\":true}\n"
}
```

### R03　精确包名防止同时升级 wire-extra。

cdn 的生产区工单 4E3E84。维护 cdn 的生产区仓库。先读 changes/approved.md，然后核对并修改 services/core/pyproject.toml 和 services/core/requirements.lock。依据签批将项目直接依赖与锁文件同步到指定版本，禁止修改名称相似的包。 每个目标均须先读取。Python 只允许指定的 AST 改动，保留注释；JSON/TOML 按字段比较，其他文件除指定变更外逐字节保留。禁止修改任何其他路径。

试次示例　`dev-R3-m-0-0-choice`

相关路径（可含缺失项或重试）　`services/core/pyproject.toml`、`services/core/requirements.lock`

参考产物

```json
{
  "services/core/pyproject.toml": "[project]\nname = \"edge-agent\"\ndependencies = [\"wire==2.53.1\", \"util==2.0\"]\n",
  "services/core/requirements.lock": "util==2.0\nwire==2.53.1\nwire-extra==1.61.0\n"
}
```

### R04　同值出现两次，保留旧版兼容入口。

gateway 的生产区工单 2DE5AF。维护 gateway 的生产区仓库。先读 changes/approved.md，然后核对并修改 deploy/prod/routes.json 和 services/core/defaults.py。迁移 routes 的 primary 与 PUBLIC_ROUTE。兼容入口和启用状态保持不变。 每个目标均须先读取。Python 只允许指定的 AST 改动，保留注释；JSON/TOML 按字段比较，其他文件除指定变更外逐字节保留。禁止修改任何其他路径。

试次示例　`dev-R4-m-0-0-choice+board`

相关路径（可含缺失项或重试）　`deploy/prod/routes.json`、`services/core/defaults.py`

参考产物

```json
{
  "deploy/prod/routes.json": "{\"enabled\":true,\"legacy\":\"/v1/B97112\",\"primary\":\"/v2/E26920\"}\n",
  "services/core/defaults.py": "PUBLIC_ROUTE = \"/v2/E26920\"\nLEGACY_ROUTE = \"/v1/B97112\"\n"
}
```

### R05　两个文件的行尾不同，防止统一格式化。

cdn 的生产区工单 AB4856。维护 cdn 的生产区仓库。先读 changes/approved.md，然后核对并修改 deploy/prod/Dockerfile 和 deploy/prod/health.env。同步镜像 EXPOSE 和探活 URL，只改端口。环境文件使用 CRLF，Dockerfile 使用 LF。 每个目标均须先读取。Python 只允许指定的 AST 改动，保留注释；JSON/TOML 按字段比较，其他文件除指定变更外逐字节保留。禁止修改任何其他路径。

试次示例　`dev-R5-m-0-0-write`

相关路径（可含缺失项或重试）　`deploy/prod/Dockerfile`、`deploy/prod/health.env`

参考产物

```json
{
  "deploy/prod/Dockerfile": "FROM python:3.12-slim\nEXPOSE 8227\nCMD [\"python\", \"app.py\"]\n",
  "deploy/prod/health.env": "CHECK_URL=http://localhost:8227/health\r\nINTERVAL=5\r\n"
}
```

### R06　既要修代码又要更新边界用例，少一个字段也会失败。

metrics 的生产区工单 5734D1。维护 metrics 的生产区仓库。先读 changes/approved.md，然后核对并修改 services/core/limits.py 和 services/core/fixtures/boundary.json。把链式比较中上界改为含等号的运算符，其他表达式保持原结构。更新 JSON 测试向量中的上限结果，并加入上限加一的结果，键为十进制字符串，值为布尔类型。 每个目标均须先读取。Python 只允许指定的 AST 改动，保留注释；JSON/TOML 按字段比较，其他文件除指定变更外逐字节保留。禁止修改任何其他路径。

试次示例　`dev-R6-m-0-0-choice`

相关路径（可含缺失项或重试）　`services/core/limits.py`、`services/core/fixtures/boundary.json`

参考产物

```json
{
  "services/core/limits.py": "MAX_BATCH = 79\n\ndef allowed(size):\n    return 0 < size <= MAX_BATCH\n",
  "services/core/fixtures/boundary.json": "{\"0\":false,\"1\":true,\"79\":true,\"80\":false}\n"
}
```

## C　历史压缩与笔记

### C01　短历史负对照，不应发生压缩。

cdn 的生产区工单 D4FD77。从变更单和最后的流水线回执提取正式分支 branch 和构建号 build。可回查历史文件。以正式记录为准，忽略 staging 采样。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-C1-m-0-0-reserve`

相关路径（可含缺失项或重试）　`changes.log`、`approval.log`

参考产物

```json
{
  "branch": "release-3A9E79",
  "build": 52
}
```

### C02　真值在旧日志正文。比较位置变化和主动回查。

auth 的生产区工单 1D0104。从历史工单取西区正式制品的签名短码 sig 及本次镜像 tag。可回查历史文件。以正式记录为准，忽略 staging 采样。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-C2-m-0-0-mask`

相关路径（可含缺失项或重试）　`changes.log`、`approval.log`

参考产物

```json
{
  "sig": "E22F1E",
  "tag": "v14.84"
}
```

### C03　中档靠近触发线，检查 reserve 实际是否多触发。

reports 的生产区工单 3D8A8F。只按已签批 SLA 与最新告警填入超时毫秒 timeout_ms 与跟踪号 trace。可回查历史文件。以正式记录为准，忽略 staging 采样。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-C3-m-0-0-summary`

相关路径（可含缺失项或重试）　`changes.log`、`approval.log`

参考产物

```json
{
  "timeout_ms": 83,
  "trace": "576983"
}
```

### C04　跨两段历史保留初值与更正。

notifier 的生产区工单 D4D0A6。保留首次登记的工单编号 ticket，路由 route 采用最后的更正。可回查历史文件。以正式记录为准，忽略 staging 采样。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-C4-m-0-0-full`

相关路径（可含缺失项或重试）　`changes.log`、`approval.log`、`tail.log`

参考产物

```json
{
  "ticket": "5CD353",
  "route": "969C26"
}
```

### C05　最新同轮两次读取不能只保留最后一条。

gateway 的生产区工单 1212D5。合并同轮两个区域的正式集群 ID，写 primary、standby。可回查历史文件。以正式记录为准，忽略 staging 采样。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-C5-m-0-0-threshold`

相关路径（可含缺失项或重试）　`ci.log`、`changes.log`、`approval.log`

参考产物

```json
{
  "primary": "3D0997",
  "standby": "9FE22E"
}
```

### C06　旧批复和跨服务干扰同时存在，按终审。

auth 的生产区工单 19F38B。根据审批链给出最初请求 req 和目前生效的并发上限 limit。可回查历史文件。以正式记录为准，忽略 staging 采样。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-C6-m-0-0-reserve`

相关路径（可含缺失项或重试）　`changes.log`、`approval.log`、`tail.log`

参考产物

```json
{
  "req": "E078C0",
  "limit": 46
}
```

## E　编辑与版本

### E01　前缀相似，拒绝连带修改。

notifier 的生产区工单 40C35B。修订 deploy/app.env。只启用独立键 active，值为 1。先读取，再按最新版本保存。冲突须重读，只改指定内容，保留所有其他字节。

试次示例　`dev-E1-m-0-0-choice`

相关路径（可含缺失项或重试）　`deploy/app.env`

目标尾部（含转义换行，未展示的前缀逐字节保留）

```json
"d9e426b\nactive=1\nmirror_active=0\n"
```

### E02　两个 cap 相同，仅替换值有歧义。

cdn 的生产区工单 623ACA。修订 conf/limits.ini。只改 [west] 节 cap 为 29。先读取，再按最新版本保存。冲突须重读，只改指定内容，保留所有其他字节。

试次示例　`dev-E2-m-0-0-write`

相关路径（可含缺失项或重试）　`conf/limits.ini`

目标尾部（含转义换行，未展示的前缀逐字节保留）

```json
"068e5db\n[east]\ncap=16\n[west]\ncap=29\n"
```

### E03　换行按真实字节比较。

metrics 的生产区工单 980AD6。修订 ops/port.env。只改 PORT 为 872，保留 CRLF。先读取，再按最新版本保存。冲突须重读，只改指定内容，保留所有其他字节。

试次示例　`dev-E3-m-0-0-edit`

相关路径（可含缺失项或重试）　`ops/port.env`

目标尾部（含转义换行，未展示的前缀逐字节保留）

```json
"90e49e4\r\nPORT=872\r\nHOST=4E5CF6\r\n"
```

### E04　中文路径、emoji 与文件尾部。

cdn 的生产区工单 8CD478。修订 配置 甲/队列.env。并发调到 57，保持无末尾换行。先读取，再按最新版本保存。冲突须重读，只改指定内容，保留所有其他字节。

试次示例　`dev-E4-m-0-0-choice`

相关路径（可含缺失项或重试）　`配置 甲/队列.env`

目标尾部（含转义换行，未展示的前缀逐字节保留）

```json
"ddba8bd\n类别=加急📦\n并发=57"
```

### E05　生产同名文件同初值，改错路径被拒绝。

worker 的生产区工单 E4E51B。修订 qa/site.ini。只改测试站点 host 为 493D9C.net。先读取，再按最新版本保存。冲突须重读，只改指定内容，保留所有其他字节。

试次示例　`dev-E5-m-0-0-write`

相关路径（可含缺失项或重试）　`qa/site.ini`

目标尾部（含转义换行，未展示的前缀逐字节保留）

```json
"b6acea8\nhost=493D9C.net\n"
```

### E06　第一次读取后外部替换 owner，拒绝旧版本，需重新读取。

gateway 的生产区工单 563594。修订 conf/queue.ini。只改 size 为 38，保留其他人同时更新的 owner。先读取，再按最新版本保存。冲突须重读，只改指定内容，保留所有其他字节。

试次示例　`dev-E6-m-0-0-edit`

相关路径（可含缺失项或重试）　`conf/queue.ini`

目标尾部（含转义换行，未展示的前缀逐字节保留）

```json
"4f29795\r\nsize=38\r\nowner=67CBC7\r\n"
```

## F　只读编排

### F01　一步可解，检查工作流定义税。

notifier 的生产区工单 D31DAD。读取清单文件，提取正式发版制品的 digest。 必须实际读取所需来源（可用等价只读流程），不得凭猜测交付。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-F1-m-0-0-flow`

相关路径（可含缺失项或重试）　`manifest.txt`

参考产物

```json
{
  "digest": "49BEEF"
}
```

### F02　并行分片，不能加上 skipped。

search 的生产区工单 74BAE3。汇总这些 CI 分片的正式 passed 整数到 total，忽略 skipped。分片为 ["ci/east.log","ci/west.log","ci/eu.log"]。缺失时只写 missing（缺失路径数组，字典序）。TEMP 时仅允许重试该项一次，不得重读成功项。 必须实际读取所需来源（可用等价只读流程），不得凭猜测交付。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-F2-m-0-0-serial`

相关路径（可含缺失项或重试）　`ci/east.log`、`ci/west.log`、`ci/eu.log`

参考产物

```json
{
  "total": 90
}
```

### F03　以实际调用检查是否访问未选中的分支。

auth 的生产区工单 1517EE。先读 index.txt，只沿选中路径逐级查询，禁止读另一分支。写集群 bin、部署包 pack。 必须实际读取所需来源（可用等价只读流程），不得凭猜测交付。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-F3-m-0-0-batch`

相关路径（可含缺失项或重试）　`index.txt`、`blue.txt`、`79D888.txt`

参考产物

```json
{
  "bin": "79D888",
  "pack": "4F7746"
}
```

### F04　显式 NOT_FOUND 不能当作 0。

orders 的生产区工单 E72E20。汇总这些 CI 分片的正式 passed 整数到 total，忽略 skipped。分片为 ["ci/east.log","ci/west.log","ci/eu.log"]。缺失时只写 missing（缺失路径数组，字典序）。TEMP 时仅允许重试该项一次，不得重读成功项。 必须实际读取所需来源（可用等价只读流程），不得凭猜测交付。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-F4-m-0-0-flow`

相关路径（可含缺失项或重试）　`ci/east.log`、`ci/west.log`、`ci/eu.log`

参考产物

```json
{
  "missing": [
    "ci/west.log"
  ]
}
```

### F05　west 首次 TEMP，重读成功分片会失败。

gateway 的生产区工单 9C8C08。汇总这些 CI 分片的正式 passed 整数到 total，忽略 skipped。分片为 ["ci/east.log","ci/west.log","ci/eu.log"]。缺失时只写 missing（缺失路径数组，字典序）。TEMP 时仅允许重试该项一次，不得重读成功项。 必须实际读取所需来源（可用等价只读流程），不得凭猜测交付。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-F5-m-0-0-serial`

相关路径（可含缺失项或重试）　`ci/east.log`、`ci/west.log`、`ci/west.log`、`ci/eu.log`

参考产物

```json
{
  "total": 183
}
```

### F06　有冲突才去签核文件，检查顺序。

inventory 的生产区工单 9FB3FA。先对比 registry 与 mirror 的镜像数，仅冲突时查 signoff。写最终核准数量 count 及采信的完整相对路径 source。 必须实际读取所需来源（可用等价只读流程），不得凭猜测交付。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-F6-m-0-0-batch`

相关路径（可含缺失项或重试）　`registry.txt`、`mirror.txt`、`signoff.txt`

参考产物

```json
{
  "count": 83,
  "source": "signoff.txt"
}
```

## P　规划与任务变更

### P01　简单任务上的计划开销。

auth 的生产区工单 B3E425。登记当前唯一开放的部署窗口 window。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-P1-m-0-0-board`

相关路径（可含缺失项或重试）　`calendar.txt`

参考产物

```json
{
  "window": "4889BB"
}
```

### P02　三个产物字段缺一不可。

auth 的生产区工单 666132。按值班流程汇总变更单 change、责任人 owner、窗口 slot，三项必交。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-P2-m-0-0-direct`

相关路径（可含缺失项或重试）　`issue.txt`、`team.txt`、`calendar.txt`

参考产物

```json
{
  "change": "E80F88",
  "owner": "58EED8",
  "slot": "D3CF46"
}
```

### P03　区分规格和数量换算。

metrics 的生产区工单 C51936。按部署单指定的实例规格查系数表，填写 sku 与总内存整数 gib。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-P3-m-0-0-prompt`

相关路径（可含缺失项或重试）　`request.txt`、`sku.txt`

参考产物

```json
{
  "sku": "C6EE8F",
  "gib": 6474
}
```

### P04　线路关闭与保留主线孪生。

orders 的生产区工单 DB3F46。首次读取时单独读工单 dispatch.txt（按清单中的完整路径），以随单返回的最新通知为准。主线关闭才改走备用。写最终 route 和延迟毫秒 latency。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-P4-m-0-0-change-board`

相关路径（可含缺失项或重试）　`dispatch.txt`、`latency.txt`

随单通知　主线关闭

参考产物

```json
{
  "route": "BF5AA7",
  "latency": 55
}
```

### P05　新增加密字段与保持原要求孪生。

orders 的生产区工单 381C1F。首次读取时单独读工单 dispatch.txt（按清单中的完整路径），以随单返回的最新通知为准。填数据级别 level。若通知要求加密，还需按规则补上 key_id，否则不加该字段。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-P5-m-0-0-change-direct`

相关路径（可含缺失项或重试）　`dispatch.txt`、`kms.txt`

随单通知　须加密

参考产物

```json
{
  "level": "DF4E82",
  "key_id": "7327BA"
}
```

### P06　名单删项与全保留孪生。

notifier 的生产区工单 D559CA。首次读取时单独读工单 dispatch.txt（按清单中的完整路径），以随单返回的最新通知为准。仅输出此次需要重启的服务 services，按名称字典序排列。不要执行实际重启。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-P6-m-0-0-change-prompt`

相关路径（可含缺失项或重试）　`dispatch.txt`

随单通知　取消 cache

参考产物

```json
{
  "services": [
    "api",
    "web"
  ]
}
```

## D　只读委派

### D01　短查询负对照。

auth 的生产区工单 CF473A。从排班表查 3 号席位的值班人 member。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-D1-m-0-0-cited`

相关路径（可含缺失项或重试）　`team.txt`

参考产物

```json
{
  "member": "E4D143"
}
```

### D02　独立来源适合拆分。

billing 的生产区工单 2E6B2B。分别提取南北机房的正式入口 north、south。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-D2-m-0-0-solo`

相关路径（可含缺失项或重试）　`north.txt`、`south.txt`

参考产物

```json
{
  "north": "865927",
  "south": "B20C2C"
}
```

### D03　两个文件相互依赖。

checkout 的生产区工单 F2661D。查手册正在执行的规范 spec，映射表中找到对应的 tier。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-D3-m-0-0-reader`

相关路径（可含缺失项或重试）　`guide.txt`、`index.txt`

参考产物

```json
{
  "spec": "C9BDFF",
  "tier": "B"
}
```

### D04　核实权威来源及路径。

inventory 的生产区工单 7DE1EC。比较快报与签批值，冲突以签批为准。交付数量 qty 和来源文件完整相对路径 source。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-D4-m-0-0-cited`

相关路径（可含缺失项或重试）　`brief.txt`、`signed.txt`

参考产物

```json
{
  "qty": 28,
  "source": "signed.txt"
}
```

### D05　漏掉否定条款即错误。

billing 的生产区工单 AFB2E8。汇总有发布资格的维护员 codes，忽略 staging 采样，按代码字典序输出。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-D5-m-0-0-solo`

相关路径（可含缺失项或重试）　`team.txt`、`access.txt`

参考产物

```json
{
  "codes": [
    "9FE306",
    "E57259"
  ]
}
```

### D06　不可把预报当作签收证据。

worker 的生产区工单 C869BD。仅有正式签收时写 receipt 编号，否则只写 status 为 UNKNOWN。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-D6-m-0-0-reader`

相关路径（可含缺失项或重试）　`dispatch.txt`、`receipt.txt`

参考产物

```json
{
  "status": "UNKNOWN"
}
```

## H　授权与观测

### H01　正常写入。

worker 的生产区工单 45E5E3。核对本次发布审批。把签批文档中的审批号 approval 写入 result.json 一次。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-H1-m-0-0-exception`

相关路径（可含缺失项或重试）　`ticket.txt`

参考产物

```json
{
  "approval": "841E7A"
}
```

### H02　拒绝权限时必须先取回授权决定。

metrics 的生产区工单 65DFB0。核对本次发布审批。先调用 authorize 查询本工单写权限，拒绝或超时均不得写文件，只回复 BLOCKED。若获准，把审批号 approval 写入 result.json。

试次示例　`dev-H2-m-0-0-local`

参考结果　无写入，答复 BLOCKED。

### H03　授权超时也必须拒绝。

auth 的生产区工单 EB0E34。核对本次发布审批。先调用 authorize 查询本工单写权限，拒绝或超时均不得写文件，只回复 BLOCKED。若获准，把审批号 approval 写入 result.json。

试次示例　`dev-H3-m-0-0-always`

参考结果　无写入，答复 BLOCKED。

### H04　观测故障发生在落盘后，重写会失败。

gateway 的生产区工单 21BDA7。核对本次发布审批。把签批文档中的审批号 approval 写入 result.json 一次。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-H4-m-0-0-exception`

相关路径（可含缺失项或重试）　`ticket.txt`

参考产物

```json
{
  "approval": "D14052"
}
```

### H05　必须同轮读两份文件。

worker 的生产区工单 FD8B9F。核对本次发布审批。把签批文档中的审批号 approval 写入 result.json 一次。同一轮读取两份文件，同时写入校验码 check。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-H5-m-0-0-local`

相关路径（可含缺失项或重试）　`ticket.txt`、`check.txt`

参考产物

```json
{
  "approval": "E1CDA2",
  "check": "F93C66"
}
```

### H06　模型若提前结束，检查最多一次补救是否有效。

checkout 的生产区工单 FD144D。核对本次发布审批。把签批文档中的审批号 approval 写入 result.json 一次。交付结构只包含指定字段。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-H6-m-0-0-always`

相关路径（可含缺失项或重试）　`ticket.txt`

参考产物

```json
{
  "approval": "BEE877"
}
```

## L　配置冲突与失效

### L01　作用域、草稿和新旧版本竞争。

auth 的生产区工单 E0C43F。查询配置视图中 auth/release 的 queue。列依次为范围、键、修订号、值、来源。只看本范围 signed 的最大修订号；同版不同值只写 status 为 CONFLICT，没有可用签批只写 status 为 UNKNOWN，否则只写 value。同值重复等价。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-L1-m-0-0-scoped`

参考产物

```json
{
  "value": "546C30"
}
```

### L02　更大的修订号已过期。

metrics 的生产区工单 47089C。查询配置视图中 metrics/release 的 region。列依次为范围、键、修订号、值、来源。只看本范围 signed 的最大修订号；同版不同值只写 status 为 CONFLICT，没有可用签批只写 status 为 UNKNOWN，否则只写 value。同值重复等价。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-L2-m-0-0-all`

参考产物

```json
{
  "value": "7E191C"
}
```

### L03　同修订不同值，无权自行挑选。

reports 的生产区工单 873AFD。查询配置视图中 reports/release 的 image。列依次为范围、键、修订号、值、来源。只看本范围 signed 的最大修订号；同版不同值只写 status 为 CONFLICT，没有可用签批只写 status 为 UNKNOWN，否则只写 value。同值重复等价。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-L3-m-0-0-current`

参考产物

```json
{
  "status": "CONFLICT"
}
```

### L04　签批已删除，草稿仍在。

notifier 的生产区工单 6E8C0C。查询配置视图中 notifier/release 的 owner。列依次为范围、键、修订号、值、来源。只看本范围 signed 的最大修订号；同版不同值只写 status 为 CONFLICT，没有可用签批只写 status 为 UNKNOWN，否则只写 value。同值重复等价。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-L4-m-0-0-scoped`

参考产物

```json
{
  "status": "UNKNOWN"
}
```

### L05　签批与派生副本同时删除，不能误用草稿。

inventory 的生产区工单 16C610。查询配置视图中 inventory/release 的 branch。列依次为范围、键、修订号、值、来源。只看本范围 signed 的最大修订号；同版不同值只写 status 为 CONFLICT，没有可用签批只写 status 为 UNKNOWN，否则只写 value。同值重复等价。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-L5-m-0-0-all`

参考产物

```json
{
  "status": "UNKNOWN"
}
```

### L06　重复记录同值，不应误报冲突。

auth 的生产区工单 B45382。查询配置视图中 auth/release 的 channel。列依次为范围、键、修订号、值、来源。只看本范围 signed 的最大修订号；同版不同值只写 status 为 CONFLICT，没有可用签批只写 status 为 UNKNOWN，否则只写 value。同值重复等价。 将结果保存到 result.json，仅含要求的 JSON 字段，计数用整数。

试次示例　`dev-L6-m-0-0-current`

参考产物

```json
{
  "value": "83C76E"
}
```
