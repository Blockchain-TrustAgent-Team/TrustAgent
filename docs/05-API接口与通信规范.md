# 08 API 接口与通信规范

**收到 HTTP 202 表示请求已受理。托管交易确认为 `VALID` 后，平台才能启动付费任务。**

| 调用方 | 目标服务 | 端口 | 用途 |
|---|---|---:|---|
| 前端 | 业务后端 | 8000 | 发布任务、确认订单、查询进度、验收 |
| 业务后端 | 规划调度服务 | 8001 | 生成方案、启动执行、重试与重做 |
| 规划调度服务 | Org2 / Org3 | 8102 / 8103 | 接单报价、执行子任务 |
| 调度及组织服务 | 业务后端 | 8000 | 上报事件、传输授权文件 |
| 业务后端 | Org4 评审服务 | 8104 | 独立复算、查询评审报告 |
| 授权服务 | Fabric 网关 | 3000 | 提交签名交易、核验链上状态 |

[前端接口](#2-前端业务接口) · [智能体服务](#3-智能体服务接口) · [区块链网关](#4-区块链网关) · [事件与恢复](#5-执行事件与断线恢复)

## 1. 通用约定

| 项目 | 规范 |
|---|---|
| 路径 | HTTP 接口统一以 `/api/v1` 开头，下表省略前缀。健康检查使用 `GET /health`，不得返回凭证。WebSocket 使用第 5 节完整路径 |
| 数据 | JSON 使用 UTF-8、`snake_case` 字段和 UTC ISO 8601 时间。积分为非负整数。文件上传使用 `multipart/form-data` |
| 身份 | 登录后携带 `Authorization: Bearer <JWT>`。服务间使用独立凭证，按任务、订单、子任务、文件和操作授权 |
| 标识 | 业务 ID 使用类型前缀加 UUID，跨服务保持不变。示例使用短编号。`X-Request-ID` 用于跟踪单次调用 |
| 写入 | 写请求携带 `Idempotency-Key`。按主体、操作和键去重。原请求重发沿用原键，参数变化返回 409，处理中返回 202 和原业务 ID，已完成则返回原结果 |
| 分页 | 请求传 `cursor`、`limit`，响应的 `data` 包含 `items`、`next_cursor` |

**统一响应**　查询成功返回 200，创建成功返回 201，异步受理返回 202 并提供资源 ID 和状态。错误响应的 `data` 可为空。[样例目录](examples/) 仅展示业务对象。

```json
{
  "code": 0,
  "message": "success",
  "data": { "task_id": "TSK-001", "status": "PLANNING" },
  "request_id": "REQ-001"
}
```

- HTTP 错误码　400 格式错误、401 未认证、403 无权限、404 资源不存在、409 冲突、422 业务约束不满足、503 服务不可用。
- 业务错误码　1xxx 身份、2xxx 任务、3xxx AI、4xxx 积分、5xxx 区块链、6xxx 验收、7xxx 文件、9xxx 内部错误。

## 2. 前端业务接口

### 任务与订单

| 方法与路径 | 请求或结果 |
|---|---|
| `POST /files` | 上传 `file`，返回文件 ID 和摘要 |
| `POST /tasks` | 提交 title、description、task_type、requirements、input_files。文件数组每项只传 file_id，后端核验归属并补齐[任务信息](examples/task.json) |
| `PATCH /tasks/{task_id}` | 传 revision、description、requirements。仅 DRAFT 或 QUOTED 可修改。版本冲突返回 409，修改后版本递增、旧方案失效，任务回到 DRAFT |
| `POST /tasks/{task_id}/plan` | 传 revision，返回 202 和 plan_id |
| `GET /tasks/{task_id}/plans` | 查询[执行方案及报价](examples/plan.json) |
| `POST /tasks/{task_id}/confirm` | 传 plan_id、plan_hash、total_amount，返回 202 和 order_id |
| `GET /orders/{order_id}` | 查询[订单](examples/order.json)及托管状态。退款后返回 REFUNDED、refund_reason、refund_tx_id、原价 total_amount 和归零的 escrow_amount |
| `POST /tasks/{task_id}/cancel` | 传 reason，仅允许取消未托管且无未决交易的任务 |
| `GET /reviews/{review_id}` | 查询[验收轮次、成果清单和投票](examples/review.json) |
| `POST /reviews/{review_id}/votes` | 传 round、artifact_manifest_hash、decision、comment。身份由签名确定，监督员仅在 DISPUTED 时投票 |
| `GET /orders/{order_id}/settlement` | 查询[分账结果](examples/settlement.json)。合约自动结算或退款，前端无手动划款入口 |

### 账户、服务与查询

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/auth/login`、`/auth/logout` | 使用 username、password 登录，或退出会话 |
| GET | `/auth/me`、`/organizations`、`/organizations/{org_id}` | 查询当前用户、组织列表或详情 |
| GET | `/agents`、`/agents/{agent_id}`、`/agents/{agent_id}/history` | 按能力筛选、查看[智能体](examples/agent.json)及服务历史 |
| POST | `/agents` | 所属组织登记名称、能力、服务标识及报价 |
| PATCH | `/agents/{agent_id}`、`/agents/{agent_id}/price` | 前者仅更新链下介绍，后者须签名，调价只影响新订单 |
| GET | `/tasks`、`/tasks/{task_id}` | 任务列表与详情 |
| GET | `/tasks/{task_id}/subtasks`、`/tasks/{task_id}/artifacts`、`/tasks/{task_id}/trace` | 子任务、成果及交易时间线 |
| GET | `/files/{file_id}`、`/files/{file_id}/download` | 查询元数据或下载授权文件 |
| POST | `/evidence/verify` | 提交 artifact_id、version 和文件，返回两份摘要及 matched |
| GET | `/reviews`、`/reviews/{review_id}/ai-report`、`/reviews/{review_id}/votes` | 验收列表、AI 报告和投票记录 |
| GET | `/wallet`、`/wallet/transactions`、`/wallet/escrows` | 余额、流水及托管明细 |
| GET | `/blockchain/overview`、`/blockchain/blocks/{number}`、`/blockchain/transactions/{tx_id}` | 网络概览、区块与交易状态 |

## 3. 智能体服务接口

### 规划与执行（8001、8102、8103）

| 目标 | 方法与路径 | 请求或结果 |
|---|---|---|
| 调度服务 | `POST /plans` | task_id、plan_id、task_revision、description、requirements、input_files |
| 调度服务 | `GET /plans/{plan_id}` | 查询规划结果 |
| 调度服务 | `POST /executions` | execution_id、task_id、plan_id、order_id、round、escrow_tx_id、锁定方案、输入文件描述及授权。校验 plan_hash 与有效订单一致 |
| 调度服务 | `POST /executions/{execution_id}/retry` | round、subtask_id、reason。首次失败交易有效且订单仍可执行时，仅重试失败项。沿用根执行和轮次，更换子执行 ID 和幂等键，attempt 改为 2 |
| 调度服务 | `POST /executions/{execution_id}/revise` | round、subtask_id、reason、review_id。首轮验收未通过后创建新根执行，round 为 2，attempt 从 1 开始 |
| Org2、Org3 | `GET /agents`、`GET /agents/{agent_id}` | 查询能力与可用状态 |
| Org2、Org3 | `POST /agents/{agent_id}/evaluate` | 传 task_id、subtask_id、required_capability、input_format、description。返回 agent_id、subtask_id、accepted、quoted_price、reason，拒单不收费 |
| Org2、Org3 | `POST /agents/{agent_id}/execute` | 传 task_id、plan_id、order_id、subtask_id、execution_id、parent_execution_id、input_files、requirements、round、attempt 及授权 |
| 调度或组织服务 | `GET /executions/{execution_id}` | 查询[执行状态](examples/execution.json)、outputs、metrics 及失败原因。执行组织签署失败记录后返回 failure_tx_id |

规划和执行异步返回 202。规划与评审使用完整文件描述，子执行的 input_files 只传文件 ID 数组。组织服务通过后端 `POST /files` 上传成果，附 task_id、execution_id、version，重做时附原 artifact_id。返回 file_id、artifact_id、sha256。禁止传入本地路径。

### 独立评审（8104）

全部必交成果存证有效且验收轮次已上链后，后端调用 Org4。

- `POST /reviews` 提交 review_id、order_id、task_id、round、description、requirements、requirements_hash、input_files、manifest、artifact_manifest_hash 和清单对应的 file_id 映射，返回 202。
- `GET /reviews/{review_id}` 查询评分报告。后端向网关查询同轮票据，投票有效后才返回 vote_tx_id。

## 4. 区块链网关

写请求由对应身份签名。网关返回 business_id、tx_id、validation_status、block_number。交易状态为 PENDING、VALID、INVALID 或 UNKNOWN。超时后按业务键和已知交易号回查，不重复扣款，不计执行失败。

| 方法与路径 | 合约操作 | 写入字段或查询用途 |
|---|---|---|
| `POST /agents`、`PATCH /agents/{id}/price` | RegisterAgent、UpdateAgentPrice | 注册或更新本组织报价 |
| `POST /orders` | CreateOrderAndEscrow | 后端补齐 order_id、task_id、task_revision、plan_id、input_hashes、requirements_hash、items、total_amount、plan_hash。买家身份来自签名 |
| `POST /orders/{id}/evidence` | SubmitEvidence | round、subtask_id、agent_id、artifact_id、version、sha256、kind |
| `POST /evidence/verify` | VerifyEvidence | 核对指定版本摘要 |
| `POST /orders/{id}/failure` | RecordFailure | 仅执行组织可提交 round、subtask_id、attempt、execution_id、error_code |
| `POST /orders/{id}/reviews` | StartReview | review_id、round、manifest、artifact_manifest_hash。逐项核验已存证版本 |
| `POST /reviews/{id}/votes` | SubmitVote | round、artifact_manifest_hash、decision。AI 附评分和报告摘要，完整报告留在链下 |
| `GET /agents/{id}`、`GET /wallets/{id}` | GetAgent、GetWallet | 查智能体或账户 |
| `GET /orders/{id}`、`GET /orders/{id}/history` | GetOrder、GetOrderHistory | 查订单及历史 |
| `GET /reviews/{id}`、`GET /orders/{id}/settlement` | GetReview、GetSettlement | 查票据或分账 |
| `GET /overview`、`GET /blocks/{number}`、`GET /transactions/{tx_id}` | 账本查询 | 网络概览、区块、交易有效性 |

订单历史按 tx_id 去重，保留同笔交易的全部动作。例如末票与分账共用一个交易 ID，时间线展示两项，流水按账户和类型区分。退款原因仅限 EXECUTION_FAILED 或 REVIEW_REJECTED，详见[订单与验收规则](03-联盟链与多智能体协作设计.md#4-订单托管与成果存证)。

## 5. 执行事件与断线恢复

1. **事件上报**　调度服务调用后端 `POST /internal/execution-events`，提交 event_id、task_id、execution_id、event_type、occurred_at、payload。规划阶段可省略 execution_id。后端核验来源，按 event_id 去重，分配任务内递增的 seq 并保存。
2. **执行登记**　调度服务先上报 AGENT_STARTED，包含子执行 ID、parent_execution_id、subtask_id、agent_id、round、attempt。后端确认保存后再派发子任务。漏报结果通过执行查询接口核实。
3. **订阅与补查**　前端携带会话订阅 `/api/v1/ws/tasks/{task_id}`，仅接收对外可见的状态、耗时与成果引用。断线或序号缺失时调用 `GET /tasks/{task_id}/logs?after_seq=N`，按 seq 升序分页，按 event_id 去重。

| 阶段 | 事件类型 |
|---|---|
| 规划与托管 | TASK_PLANNING、AGENT_ACCEPTED、PLAN_CREATED、ORDER_ESCROWED |
| 任务执行 | EXECUTION_STARTED、AGENT_STARTED、AGENT_PROGRESS、AGENT_COMPLETED、AGENT_FAILED |
| 交付与验收 | ARTIFACT_CREATED、EVIDENCE_COMMITTED、AI_REVIEW_COMPLETED、VOTE_SUBMITTED |
| 订单结束 | ORDER_SETTLED、ORDER_REFUNDED、TASK_COMPLETED |

AGENT_FAILED 附 subtask_id、round、attempt 和已知的 failure_tx_id。链上成功事件仅由后端核实 VALID 后发布。ORDER_REFUNDED 附 order_id、total_amount、refund_reason、refund_tx_id。

## 附录　数据格式与校验规则

### 销售分析交付约定

| 对象 | 规范 |
|---|---|
| 销售明细 | record_id、date（YYYY-MM-DD）、region、product、quantity（正整数）、amount（元，最多两位小数）。首版不含退货 |
| 清洗 | 完全重复保留首行，同 ID 冲突隔离整组。缺字段或非法行隔离并计数 |
| analysis.json | currency 固定 CNY，total_fen 为总额，valid_rows 为有效行数。按 amount 汇总为整数分 |
| 分组统计 | monthly（month、amount_fen）按月升序，regions（region、amount_fen）按地区名排序。top_products（product、quantity）按销量降序取前五，同量按产品名排序 |
| 交付类型 kind | 清洗 cleaned_table 和 change_log，统计 analysis，绘图 chart，洞察 insight，报告 report。只核验已购项，每项附 file_id、sha256、用途及行数或耗时 |
| 一致性 | 图表和报告引用同版分析。报告列明数据范围、排除行数、关键数值与限制 |
| 执行限制 | 拒绝循环依赖、缺输入、未知工具及未声明收费项。禁止直接执行模型生成的代码 |

### AI 评审计分

准确性 30 分、需求覆盖 25 分、成果完整 20 分、图表 15 分、报告逻辑 10 分。程序独立复算，模型只评文字。仅清洗任务复核清洗行为。保留分项、证据、评语和模型配置。

- **同意**　按 `100 × 实得分 / 适用满分` 折算，未舍入得分达到 80 且关键检查通过。
- **反对**　得分不足、金额错误、确认缺项或摘要不符。
- **暂不投票**　文件暂时无法读取或评审超时。

### 共用摘要与核验

文件摘要对原始字节计算。下列结构摘要对规范 JSON 的 UTF-8 字节计算 SHA-256，输出 64 位小写十六进制。递归按 ASCII 字段名升序排列对象键，无 BOM、空格或末尾换行。保留非 ASCII 原文，不做 HTML 转义，字符串内转义按 JSON.stringify，数值仅用安全整数。数组保留原序，清单另按下表排序。

|字段|参与计算的对象|
|---|---|
|requirements_hash|task.json 的 description 和 requirements 组成的对象，保留需求列表顺序|
|plan_hash|order.json 的 task_id、task_revision、plan_id、input_hashes、requirements_hash、items、total_amount 组成的对象。items 按 plan.json 子任务原序逐项选取 subtask_id、agent_id、org_id、capability、price、dependencies。输入哈希按任务文件顺序取值|
|artifact_manifest_hash|review.json 的 manifest 数组本身，每项只含 artifact_id、version、sha256。按 ASCII ID 升序、版本数值升序，当前清单同一 ID 只出现一次|

后端根据任务快照复算需求摘要。合约根据锁定字段复算 plan_hash，按存证记录核验清单，投票时核对轮次和摘要。原始需求保留在链下。

**链码校验**　积分及运算结果用 `Number.isSafeInteger` 检查且非负。合约禁用本机时间、随机数和外部 API。成果与失败记录校验同一订单的当前轮次和签名组织，同轮已交付的子任务不再记失败。两次失败使用不同 execution_id，重复请求不累计。
