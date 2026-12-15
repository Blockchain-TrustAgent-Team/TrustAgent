# 08 API 接口与通信规范

## 共同约定

除健康检查与 WebSocket，以下路径均相对 /api/v1。JSON UTF-8，snake_case，UTC ISO 8601，积分整数。用户请求携带 Bearer JWT，跨服务用独立凭证和任务级授权。写请求带 Idempotency-Key，同一业务同键重试不得重复执行。X-Request-ID 贯穿日志。ID 示例使用短编号，生产生成类型前缀加 UUID。父执行用 execution_id，子执行用独立 execution_id 和 parent_execution_id。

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
|POST /tasks/{task_id}/plan，GET /tasks/{task_id}/plans|需求版本 → 202 plan_id；查[方案](examples/plan.json)|
|POST /tasks/{task_id}/confirm|plan_id、plan_hash、确认总价 → 202 order_id，查[订单](examples/order.json)确认托管|
|POST /tasks/{task_id}/cancel|reason → 仅未托管且无未决交易时取消|
|GET /tasks/{task_id}/subtasks，/logs，/artifacts，/trace|后三者接在同一任务路径后，分别查子任务、日志、成果、交易时间线。日志支持 after_seq|
|GET /orders/{order_id}，GET /orders/{order_id}/settlement|订单状态或[分账](examples/settlement.json)|
|GET /reviews，GET /reviews/{review_id}，GET /reviews/{review_id}/ai-report，GET /reviews/{review_id}/votes|按权限查[验收](examples/review.json)、评分及票据|
|POST /reviews/{review_id}/votes|round、artifact_manifest_hash、decision、comment → 提交当前授权人的票|
|GET /wallet，GET /wallet/transactions，GET /wallet/escrows|当前账户、流水及冻结明细|
|GET /blockchain/overview，GET /blockchain/blocks/{number}，GET /blockchain/transactions/{tx_id}|网络概览、区块和交易有效性|

待确认退款方案使用 POST /orders/{order_id}/refund-requests 和 POST /orders/{order_id}/refund-approvals，分别授权，不允许直接结算。

## 后端 → 规划 8001、评审 8104

|方法和路径|请求 → 结果|
|---|---|
|POST /plans，GET /plans/{plan_id}|task_id、plan_id、description、requirements、input_files → 202，完成后返回方案|
|POST /executions，GET /executions/{execution_id}|execution_id、task_id、plan_id、order_id、escrow_tx_id 及授权 → 202，查[执行](examples/execution.json)|
|POST /executions/{execution_id}/retry 或 /revise|subtask_id、reason，重做附 review_id → 新尝试或新根执行|
|POST /reviews，GET /reviews/{review_id}|review_id、order_id、round、requirements、input_files、manifest、artifact_manifest_hash → 202，完成返回评分与 vote_tx_id|

## 08 → Org2 8102 / Org3 8103

- GET /agents 与 GET /agents/{agent_id} 查询能力及状态。
- POST /agents/{agent_id}/evaluate 传 task_id、subtask_id、required_capability、input_format、description。返回 accepted、quoted_price、reason、agent_id、subtask_id。拒绝不产生收费。
- POST /agents/{agent_id}/execute 传子 execution_id、parent_execution_id、order_id、subtask_id、input_files、requirements、attempt 和执行授权。返回 202。GET /executions/{execution_id} 返回状态、outputs、metrics、错误原因。
- 内部文件通过后端同一 /files 接口使用任务级凭证传输。上传产物增加 task_id、execution_id、version，返回 file_id、artifact_id、sha256。禁止传入任意本地路径。

## 授权服务 → 网关 3000

所有写请求由对应身份实例签署。返回 business_id、tx_id、validation_status、block_number。确认前为 PENDING，确认后 VALID 或 INVALID。超时保留 UNKNOWN，查交易后再更新。详细约束见 [06 合约](06-智能合约设计.md)。

|路径|合约或查询|
|---|---|
|POST /agents，GET /agents/{id}，PATCH /agents/{id}/price|RegisterAgent、GetAgent、UpdateAgentPrice|
|POST /orders，GET /orders/{id}，GET /orders/{id}/history|CreateOrderAndEscrow、GetOrder、GetOrderHistory|
|POST /orders/{id}/evidence，POST /evidence/verify|SubmitEvidence、VerifyEvidence|
|POST /orders/{id}/reviews，POST /reviews/{id}/votes，GET /reviews/{id}|StartReview、SubmitVote、GetReview|
|GET /wallets/{id}，GET /orders/{id}/settlement|GetWallet、GetSettlement|
|POST /orders/{id}/failure，/refund-requests，/refund|同一订单前缀，RecordFailure、RequestRefund、RefundOrder|
|GET /overview，GET /blocks/{number}，GET /transactions/{tx_id}|账本查询，返回实际区块与交易状态|

## 事件与恢复

08 → 04 用 POST /internal/execution-events 提交 event_id、task_id、execution_id、event_type、occurred_at、payload。04 去重、分配任务内递增 seq 后持久化。前端通过 /api/v1/ws/tasks/{task_id} 带会话订阅，断线后按 after_seq 补拉。只转发外部可见状态、耗时和产物引用。

事件类型 TASK_PLANNING、PLAN_CREATED、AGENT_ACCEPTED、ORDER_ESCROWED、EXECUTION_STARTED、AGENT_STARTED、AGENT_PROGRESS、AGENT_COMPLETED、AGENT_FAILED、ARTIFACT_CREATED、EVIDENCE_COMMITTED、AI_REVIEW_COMPLETED、VOTE_SUBMITTED、ORDER_SETTLED、TASK_COMPLETED。链上成功类事件只能由 04 核验 VALID 后发布，不能接受 AI 自报。
