# 08 API 接口与通信规范

## 共同约定

除健康检查与 WebSocket，以下路径均相对 /api/v1。JSON UTF-8，snake_case，UTC ISO 8601，积分整数。用户请求携带 Bearer JWT，跨服务用独立凭证和任务级授权。写请求带 Idempotency-Key，同一业务同键重试不得重复执行。X-Request-ID 贯穿单次调用日志。重试复用 Idempotency-Key，按调用主体、操作和键去重。相同键不同请求体返回 409，处理中返回原业务 ID 和 202，已完成返回原结果。ID 示例使用短编号，生产生成类型前缀加 UUID。父执行用 execution_id，子执行用独立 execution_id 和 parent_execution_id。

响应包为 {"code":0,"message":"success","data":{},"request_id":"REQ-001"}。示例目录仅展示 data 中的领域对象，创建请求只取下表所列字段。列表 data 含 items、next_cursor；查询传 cursor、limit。创建成功 201，异步受理 202 返回资源 ID 和 status，查询 200。错误 data 可空。400 格式、401 未登录、403 越权、404 不存在、409 状态冲突、422 约束不满足、503 服务不可用。业务码 1xxx 身份、2xxx 任务、3xxx AI、4xxx 积分、5xxx 链、6xxx 验收、7xxx 文件、9xxx 内部。GET /health 不返回凭证。

## 前端 → 后端 8000

|方法和路径|输入 → 结果|
|---|---|
|POST /auth/login，GET /auth/me，POST /auth/logout|username、password → 会话与用户；读取或退出当前会话|
|GET /organizations，GET /organizations/{org_id}|列表或单个组织|
|GET /agents，GET /agents/{agent_id}，GET /agents/{agent_id}/history|能力过滤 → [注册对象](examples/agent.json)及服务历史|
|POST /agents，PATCH /agents/{agent_id}，PATCH /agents/{agent_id}/price|名称、能力、登记服务、报价 → 授权组织确认写入，改价只影响新订单|
|POST /files，GET /files/{file_id}，GET /files/{file_id}/download|multipart 的 file → 文件 ID、摘要、元数据；授权下载原字节|
|POST /evidence/verify|artifact_id、version、待验文件 → 两份哈希及 matched|
|POST /tasks，GET /tasks，GET /tasks/{task_id}|title、description、task_type、requirements、input_files → [任务](examples/task.json)|
|POST /tasks/{task_id}/plan，GET /tasks/{task_id}/plans|revision → 202 plan_id；查[方案](examples/plan.json)|
|POST /tasks/{task_id}/confirm|plan_id、plan_hash、total_amount → 202 order_id，查[订单](examples/order.json)确认托管|
|POST /tasks/{task_id}/cancel|reason → 仅未托管且无未决交易时取消|
|GET /tasks/{task_id}/subtasks，/logs，/artifacts，/trace|后三者接在同一任务路径后，分别查子任务、日志、成果、交易时间线。日志支持 after_seq|
|GET /orders/{order_id}，GET /orders/{order_id}/settlement|订单状态或[分账](examples/settlement.json)|
|GET /reviews，GET /reviews/{review_id}，GET /reviews/{review_id}/ai-report，GET /reviews/{review_id}/votes|按权限查[验收](examples/review.json)、评分及票据|
|POST /reviews/{review_id}/votes|round、artifact_manifest_hash、decision、comment → 提交当前授权人的票|
|GET /wallet，GET /wallet/transactions，GET /wallet/escrows|当前账户、流水及冻结明细|
|GET /blockchain/overview，GET /blockchain/blocks/{number}，GET /blockchain/transactions/{tx_id}|网络概览、区块和交易有效性|

### 字段与授权

- POST /tasks 的 input_files 为含 file_id 的对象数组。后端校验所有权并补齐文件名、摘要，发布者从登录身份取得。PATCH /tasks/{task_id} 接收 revision、description、requirements，仅允许 DRAFT 或 QUOTED，版本冲突返回 409。更新后递增 revision，旧方案失效，任务回到 DRAFT，再发起规划。
- 规划、评审的 input_files 使用任务对象中的文件描述。子执行沿用 execution.json 的文件 ID 数组。授权绑定订单、子任务、文件与操作，服务不可仅凭 ID 获取任意文件。
- 任务日志补拉路径为 GET /tasks/{task_id}/logs?after_seq=N，按 seq 升序分页。08 上报时规划阶段可省略 execution_id，04 校验来源、持久化并补 seq。前端按 event_id 去重，发现缺口补拉。AI 评审报告的 vote_tx_id 仅在投票有效后返回。
- 通用 PATCH /agents/{agent_id} 仅更新链下介绍。归属、能力、价格不能借此改写。价格变更通过专有接口签名。

- 退款后 GET /orders/{order_id} 返回 status=REFUNDED、refund_reason（EXECUTION_FAILED 或 REVIEW_REJECTED）、refund_tx_id、原价 total_amount 和 escrow_amount=0。前端显示退回金额、原因和交易链接，无退款按钮。

## 后端 → 规划 8001、评审 8104

|方法和路径|请求 → 结果|
|---|---|
|POST /plans，GET /plans/{plan_id}|task_id、plan_id、task_revision、description、requirements、input_files → 202，完成后返回方案|
|POST /executions，GET /executions/{execution_id}|execution_id、task_id、plan_id、order_id、round、escrow_tx_id 及授权 → 202，查[执行](examples/execution.json)|
|POST /executions/{execution_id}/retry 或 POST /executions/{execution_id}/revise|round、subtask_id、reason，重做附 review_id → 新尝试或新根执行|
|POST /reviews，GET /reviews/{review_id}|review_id、order_id、round、requirements、input_files、manifest、artifact_manifest_hash → 202，完成返回评分与 vote_tx_id|

## 08 → Org2 8102 / Org3 8103

- GET /agents 与 GET /agents/{agent_id} 查询能力及状态。
- POST /agents/{agent_id}/evaluate 传 task_id、subtask_id、required_capability、input_format、description。返回 accepted、quoted_price、reason、agent_id、subtask_id。拒绝不产生收费。
- POST /agents/{agent_id}/execute 传子 execution_id、parent_execution_id、order_id、subtask_id、input_files、requirements、round、attempt 和执行授权。返回 202。GET /executions/{execution_id} 返回状态、outputs、metrics、错误原因。执行失败由组织服务签署并返回 failure_tx_id，交易未知时按业务键补查。
- 内部文件通过后端同一 /files 接口使用任务级凭证传输。上传产物增加 task_id、execution_id、version，重做时附原 artifact_id，返回 file_id、artifact_id、sha256。禁止传入任意本地路径。

## 授权服务 → 网关 3000

所有写请求由对应身份实例签署。返回 business_id、tx_id、validation_status、block_number。确认前为 PENDING，确认后 VALID 或 INVALID。超时保留 UNKNOWN，查交易后再更新。详细约束见 [06 合约](06-智能合约设计.md)。

|路径|合约或查询|
|---|---|
|POST /agents，GET /agents/{id}，PATCH /agents/{id}/price|RegisterAgent、GetAgent、UpdateAgentPrice|
|POST /orders，GET /orders/{id}，GET /orders/{id}/history|CreateOrderAndEscrow、GetOrder、GetOrderHistory|
|POST /orders/{id}/evidence，POST /evidence/verify|SubmitEvidence、VerifyEvidence|
|POST /orders/{id}/reviews，POST /reviews/{id}/votes，GET /reviews/{id}|StartReview、SubmitVote、GetReview|
|GET /wallets/{id}，GET /orders/{id}/settlement|GetWallet、GetSettlement|
|POST /orders/{id}/failure|RecordFailure，仅限对应的执行组织服务|
|GET /overview，GET /blocks/{number}，GET /transactions/{tx_id}|账本查询，返回实际区块与交易状态|

### 网关写入的最小字段

- 创建订单传 [订单样例](examples/order.json) 的 order_id、task_id、task_revision、plan_id、input_hashes、requirements_hash、items、total_amount 和 plan_hash。买家从签名映射取得，状态、托管额及交易 ID 由服务返回。04 负责把前端确认请求展开为这些字段。
- 提交失败传 round、subtask_id、attempt、execution_id、error_code。提交成果传 round、subtask_id、agent_id、artifact_id、version、sha256 和产物用途 kind。新轮次传 review_id、round、manifest、artifact_manifest_hash。后端按 (artifact_id, version) 解析授权文件，上传凭证不能代替已确认存证。
- 投票传 round、artifact_manifest_hash、decision，AI 附评分和评审报告摘要。投票身份取自签名，完整评语和报告留在链下。末票与结算共用交易 ID，查询流水时按账户和类型区分。

### 跨服务恢复约定

- 04 向 8001 提交执行时同时传已锁定的方案快照和原始文件描述。08 校验 plan_hash 与有效托管订单一致。子执行 input_files 为 file_id 数组，另传 task_id 和 plan_id。04 核实首次失败交易 VALID 且订单仍可执行后调用 retry，沿用根和轮次，换子 execution_id 和幂等键，attempt 从 1 变 2。网络请求重发沿用原键。首轮被拒后调用 revise 使用 round=2 和新根，attempt 从 1 开始。重新规划必须重新确认。
- 08 先向 04 上报 AGENT_STARTED，带子 execution_id、parent_execution_id、subtask_id、agent_id、round 和 attempt，04 持久化确认后再调用组织服务，避免上传时查不到子执行。04 通过 GET /executions/{execution_id} 补查漏报结果。聚合执行完成后按实际存证交易的有效性开启验收。
- 04 调用网关创建轮次并确认有效后，向 8104 提交评审，同时传 task_id、description、requirements_hash 和清单对应的 file_id 映射。评审核验原始需求、输入和成果摘要。04 通过 GET /reviews/{review_id} 分别向 8104 查询报告和网关查询票据。监督员只在 DISPUTED 时收到待办。
- 按订单查询历史时合并订单、证据、验收、结算或退款各类记录。按 tx_id 去重并保留事件类型。同一交易的末票与分账、末票与退款或失败与退款分别展示两个动作。

## 事件与恢复

08 → 04 用 POST /internal/execution-events 提交 event_id、task_id、execution_id、event_type、occurred_at、payload。04 去重、分配任务内递增 seq 后持久化。前端通过 /api/v1/ws/tasks/{task_id} 带会话订阅，断线后按 after_seq 补拉。只转发外部可见状态、耗时和产物引用。

事件类型 TASK_PLANNING、PLAN_CREATED、AGENT_ACCEPTED、ORDER_ESCROWED、EXECUTION_STARTED、AGENT_STARTED、AGENT_PROGRESS、AGENT_COMPLETED、AGENT_FAILED、ARTIFACT_CREATED、EVIDENCE_COMMITTED、AI_REVIEW_COMPLETED、VOTE_SUBMITTED、ORDER_SETTLED、ORDER_REFUNDED、TASK_COMPLETED。链上成功类事件只能由 04 核验 VALID 后发布，不能接受 AI 自报。AGENT_FAILED 携带子任务、轮次、尝试次数及已知的 failure_tx_id。ORDER_REFUNDED 由 04 发布，携带 order_id、total_amount、refund_reason、refund_tx_id。
