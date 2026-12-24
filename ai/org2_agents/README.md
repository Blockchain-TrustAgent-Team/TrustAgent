# 09 · Org2 清洗与销售分析

本模块实现 CleanBot（`data_cleaning`，100 积分）和 DataPro（`data_analysis`，200 积分）。使用确定性 Python 计算，不需要模型密钥。代码只修改 Org2 自有文件，不读写其他服务数据库。

## 单独演示

在仓库根目录执行（已有虚拟环境时将 `python` 换为 `.\.venv\Scripts\python.exe`）：

```powershell
python -m ai.org2_agents.demo
```

读取 `datasets/sales/sales.csv`、`sales.xlsx`，分别在忽略提交的 `runtime/org2-demo/csv/` 和 `runtime/org2-demo/xlsx/` 生成 `cleaned.csv`、`changes.json`、`analysis.json`。此命令仅演示文件处理，不创建订单、不伪造交易。

两种输入均应为 5 行，去重后 4 行、45000 分。月度为 18000/27000 分，华东/华南为 31000/14000 分，商品 B/A 销量为 4/3。原始文件不变。

## 启动 HTTP 服务

```powershell
python dev.py org2-agents
```

文档为 `http://127.0.0.1:8102/docs`。启动只依赖仓库已有 FastAPI、openpyxl 等依赖，无新增正式依赖。`GET /health` 无需认证；健康检查通过只代表进程在线。

在本机 `.env` 中设置下列项，令牌分别由对应负责人配置，不提交真实值：

```dotenv
ORG2_CALLER_TOKEN=<08 调度调用 Org2 的独立令牌>
ORG2_BACKEND_TOKEN=<04 授予 Org2 的文件操作令牌>
ORG2_GATEWAY_TOKEN=<05 绑定 Org2 签名实例的令牌>
# 可选，默认使用仓库 storage/org2
ORG2_STORAGE_DIR=./storage/org2
```

后端和网关地址沿用根目录 `.env.example` 的 `BACKEND_URL`、`BLOCKCHAIN_GATEWAY_URL`。正式服务启动时及每 5 秒使用 `ORG2_CALLER_TOKEN` 查询后端的本组织登记目录，后端须配置同一值。CleanBot 使用 `service_key=org2-cleaning`、能力 `data_cleaning`，DataPro 使用 `org2-analysis`、能力 `data_analysis`。注册交易确认有效后自动加载真实编号、名称和当前报价，无需填写 `ORG2_CLEAN_AGENT_ID`、`ORG2_ANALYSIS_AGENT_ID`，旧值不再读取。服务可先启动，注册完成后自动接入，无需重启。

目录尚无已确认登记时列表为空；目录访问失败时业务接口返回 503 并暂停接单，健康检查仍可用，恢复连接后自动重试。执行中已持有的目录保留，避免丢失未决任务的编号。所有业务接口均要求 `Authorization: Bearer <ORG2_CALLER_TOKEN>`；写请求还要求 `Idempotency-Key`。自动接入不替代独立的网关签名凭证配置。

|接口（前缀 `/api/v1`）|行为|
|---|---|
|`GET /agents`、`GET /agents/{agent_id}`|能力、固定价格、AVAILABLE/BUSY，以及 supported_inputs/outputs；输入 csv/xlsx，清洗输出 csv/json，统计输出 json|
|`POST /agents/{agent_id}/evaluate`|使用文档 05 接单请求；能力、格式不符或忙碌时明确拒单，不收费、不占资源；成功 reason 为空字符串，拒单有原因；幂等重放返回原判断|
|`POST /agents/{agent_id}/execute`|使用 `docs/examples/execute_request.json` 字段；第一版只接受一个 CSV/XLSX 文件 ID；可传 file_token 作为子执行文件授权，仅在工作线程内使用，不参与请求指纹、不落库、不替换网关签名凭证；异步返回 202|
|`GET /executions/{execution_id}`|查询真实状态、已有效存证的成果、行数、计算耗时、失败或待核验原因；未决执行触发回查|

业务 ID 原样传递；禁止额外请求字段，包括自报签名人、本地路径、任意工具。新执行先查订单、分工及托管交易 VALID，再受理。第一次必须 round=1/attempt=1；同轮重试 attempt=2 必须能回查到另一子执行的有效首次失败记录；第二轮只接收 REVISING 订单。Org2 不自行发起重试、免费重做或退款，均由 08/链码按业务规则控制。

执行日志持久化到 Org2 自有 SQLite。执行 ID、操作幂等键及 `(order_id, round, subtask_id, attempt)` 唯一，重复请求不重复执行。单进程串行处理，最多 16 个未完成执行；请使用一个 Uvicorn worker。启动和执行查询均可恢复未决任务；上传使用原幂等键，链上写请求发出后只按业务键回查。网络超时、鉴权/适配错误和未知交易不计计算失败。计算失败在失败记录 VALID 后才对外标为 FAILED；全部成果存证 VALID 后才标为 COMPLETED。

成果及失败记录的业务键查询可能只返回元数据和 `tx_id`。缺少 `validation_status` 时，Org2 按该交易号继续查询 `/transactions/{tx_id}`，确认 VALID 后才推进状态。UNKNOWN、PENDING 或回查编号不一致时继续等待，保持原执行编号及幂等键，不重发已提交交易。

直连 Gateway 的成果存证键为 `<execution_id>-evidence-<kind>`，失败上报键为 `<execution_id>-failure`，符合 `^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$`。发送前持久化原键和提交意图，同一操作恢复使用原键；每次 HTTP 请求只有一个 `Idempotency-Key`，另生成独立的 `X-Request-ID`。后端授权成果上传继续使用原有 `<execution_id>:upload:<kind>` 兼容键。

只有本机发送前确定拒绝（例如缺少凭证或键不合法）才视为未提交；修复配置后可按原业务标识重试。超时、网络异常、HTTP 错误、无效响应，以及持久化意图后退出，都继续按业务键回查。HTTP 400/4000 也可能来自签名服务，不能仅凭该码判定没有提交。旧版本只有 submitted/failure_submitted 标志，没有原键或明确拒绝证据；不因旧键含冒号、缺交易号或查询 404 自动清除标志。

检查当前配置位置的未决记录（只读，不创建库、不发交易、不输出令牌）：

```powershell
python -m ai.org2_agents.audit_submissions
# 或显式指定 Org2 自有数据库备份
python -m ai.org2_agents.audit_submissions --database <Org2执行库路径>
```

`NOT_SUBMITTED` 表示没有未决写意图，`UNKNOWN` 表示新版本已保存写意图，`UNKNOWN_LEGACY` 表示旧版本的写意图。后两种均只回查。实际旧记录须由 09 会同 04/05 核实原始请求、网关拒绝发生阶段和交易回执，不能直接修改其他服务数据库。查到完整匹配且 VALID 的业务记录后，执行恢复会继续完成本地同步。

## 清洗与输出约定

重试前按订单、轮次、子任务和首次 attempt 查询失败业务记录，核对原执行编号，再使用记录的 tx_id 单独查询交易并确认 VALID。业务记录本身不要求包含 validation_status；交易未决时不受理重试，不增加失败次数。

- 只接受 UTF-8（允许 BOM）CSV 和单工作表 `.xlsx`，不支持旧 `.xls`。表头恰好为 `record_id,date,region,product,quantity,amount`（可调整列顺序）。最多 10 MiB 输入、100000 行、每格 4096 字符；XLSX 解压总量最多 50 MiB、内部文件最多 1000 个。
- 完全重复保留首行；同 ID 内容不同则隔离整组，包含组内的重复行和非法行。缺字段、错误日期、非正整数数量、负金额、超过两位小数金额等行隔离并记录源行号、原值及原因。金额允许零，不接受退货。字段首尾空白、公式或可能触发公式的文本隔离，不自动改写。
- `cleaned.csv` 保留合法字段原值，UTF-8 BOM 便于 Excel 打开；`changes.json` 含输入/有效/排除行数、按原因计数、变更明细和源摘要。
- `analysis.json` 含 `currency=CNY`、整数 `total_fen`、`valid_rows`、`date_range`、`monthly`、`regions`、`top_products`、`source_sha256`。按月、地区名升序；商品按销量降序、同量按名称升序，最多五项。金额用 Decimal 转整数分，不使用浮点累加，汇总限制在 JavaScript 安全整数内。
- DataPro 不静默清洗：发现脏输入时明确失败，用户应改传合规文件或重新规划清洗。清洗步骤只交付 `cleaned_table`、`change_log`；统计步骤交付 `analysis`，不额外提供未购收费项。
- 文件和公式均为不可信输入；不执行 Excel 公式、宏、外链、模型生成代码，拒绝 XML DTD/实体。用户文件不上传到模型。

## 跨组交接与待联调项

保持文档 05 的路径和已有请求字段；未改共享协议、04 后端、05 网关、08 调度或 10 报告代码。以下响应细节是本模块的适配要求，尚需对应负责人确认，不能作为已完成全链路的证据：

|负责人|交接内容|
|---|---|
|04 文件与权限|`GET /files/{id}` 返回 `task_id, filename, sha256`；前置成果还需 `artifact_id, version, kind, subtask_id`。后端按已登记子执行授权下载，只能访问本任务本子执行文件。`POST /files` 接收 multipart 的 file、task_id、execution_id、version、kind，重做附原 artifact_id；返回 file_id、artifact_id、sha256，按幂等键重放。重做从 Org2 自有持久化作业中读取同订单、同子任务较早执行的成果映射，沿用 artifact_id 并增加 version；不调用买家的成果列表接口。旧映射缺失时保持待核验，不生成替代编号。|
|05/06 网关与存证|Org2 令牌绑定独立签名实例。订单查询返回锁定分工、input_hashes、escrow_tx_id；交易查询返回 validation_status。成果提交返回 tx_id/validation_status；成果业务键回查还返回 order_id、round、subtask_id、agent_id、artifact_id、version、sha256、kind。失败记录查询返回 round、subtask_id、attempt、execution_id、tx_id、validation_status。未知期间保留日志，查询未找到也不盲目重发。|
|08 调度|先上报 AGENT_STARTED 并取得后端文件授权，再派发；保持全局 ID、轮次、尝试和根执行关联；读取结果后上报执行事件。接单拒绝或状态变更后重新报价；定期查询未决执行。|
|10 图表/报告/独立评审|使用同版 analysis，按整数分解释金额；清洗排除行数与证据从 change_log/执行 metrics 获取；评审仍应从原表独立复算。|

若写意图持久化后进程恰好在发送前退出，本模块会保守地只回查，可能保持待核验；需由 04/05 协调已发送状态和业务键查询能力后恢复，不能靠更换执行 ID 绕过。main 已包含 [08/09/10 组内联调适配](../orchestrator/联调记录.md)；真实授权文件服务、Org2 签名、Fabric 存证及重试退款仍需实际环境验证。本次校验范围及环境限制见 [联调修复记录](联调修复记录.md)。

## 校验记录

```powershell
python -m pip install -r ai/org2_agents/requirements-test.txt
python -m unittest discover -s ai/org2_agents/tests -v
python -m ai.org2_agents.demo
```

本机 Python 3.10.9、FastAPI 0.136.1、Pydantic 2.13.3、openpyxl 3.1.5、httpx 0.28.1；与根目录锁定版本不同，待团队环境验证。测试用外部服务响应只存在于 tests，不进入正式运行路径。

2026-12-22 本次结果：Org2 的 42 项测试通过；联合 08 调度和 bridge 回归为 77 passed、2 skipped（Windows 不测试 POSIX 权限）。CSV、XLSX 演示均得到 4 行、45000 分。完整 AI 集成测试因本机 Python 3.10 缺少后端/Org3 使用的 datetime.UTC 而在收集时阻塞，未验证通过。完整命令及未测项见 [联调修复记录](联调修复记录.md)。
