# 05 API 接口与通信规范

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

**统一响应**　查询成功返回 200，创建成功返回 201，异步受理返回 202 并提供资源 ID 和状态。错误响应的 `data` 可为空。接口样例仅展示业务对象。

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

### 文件授权与签名

- 用户以登录身份操作本人的任务。服务通过 `Authorization: Bearer <service_token>` 认证，后端按任务和子执行登记允许读取的 file_id 及上传权限。评审服务仅可读取本轮输入和清单内版本。跨订单访问返回 403。
- 网关按已认证主体选择隔离的签名实例。买家确认与监督裁决均核验对应用户授权。Org1 平台只调度及开启验收。Org2、Org3 各自签署成果和失败记录。新规则禁止 AI 投票，Org4 AI 仅为旧 MULTI_V1 轮次保留投票兼容。请求体不得指定签名人。
- 新订单、投票和执行的异步响应包含对应资源 ID。确认结果未知时禁止更换幂等键重发。

## 2. 前端业务接口

### 任务与订单

| 方法与路径 | 请求或结果 |
|---|---|
| `POST /files` | 上传 `file`，返回文件 ID 和摘要。用户附件支持 CSV、XLSX、PDF、TXT、MD、JSON、PNG、JPG/JPEG，每个不超过 16 MiB；表格限制 10 万数据行、128 列。上传不代表所选服务能处理该材料 |
| `POST /tasks` | 提交 title、description、requirements；task_type 默认 GENERAL，input_files 可省略或为空、最多 10 项，可选 deadline 仅作提醒。文件数组每项只传 file_id，后端核验归属并补齐任务信息 |
| `PATCH /tasks/{task_id}` | 传 revision、description、requirements；可选 input_files 为完整附件列表，省略保留原列表，空数组移除全部输入关联。仅 DRAFT 或 QUOTED 可修改。版本冲突返回 409，修改后版本递增、旧方案失效，任务回到 DRAFT；历史文件不删除、不可关联到其他任务 |
| `POST /tasks/{task_id}/plan` | 传 revision，返回 202 和 plan_id |
| `GET /tasks/{task_id}/plans` | 查询执行方案及报价 |
| `POST /tasks/{task_id}/confirm` | 传 plan_id、plan_hash、total_amount，总价须为正整数积分。旧方案或报价变化返回 409，需重新规划。受理返回 202 和 order_id |
| `GET /orders/{order_id}` | 查询订单及托管状态。退款后返回 REFUNDED、refund_reason、refund_tx_id、原价 total_amount 和归零的 escrow_amount |
| `POST /tasks/{task_id}/cancel` | 传 reason，仅允许取消未托管且无未决交易的任务 |

任务可先保存需求，再补充材料。规划失败时任务回到 DRAFT，查询任务的 `planning_reason` 显示本版本最近一次规划失败原因；修改需求或重新规划后清除旧提示。当前接入的执行服务仅支持销售分析，需要且只处理一份 CSV/XLSX，包含唯一的 `record_id,date,region,product,quantity,amount` 列。缺少必要材料或任务不受支持时不能生成可托管报价；后端在接受销售服务报价前重新读取原件校验，避免付费后才发现材料不符。通用附件入口不代表已实现其他领域的执行服务。
| `GET /reviews/{review_id}` | 查询验收轮次、成果清单和投票 |
| `GET /reviews/{review_id}/context` | 返回 task、order、当前轮 artifacts，以及 history（同订单截至本轮的各轮验收、votes 和对应版本 artifacts）。买家限本人订单；Org4 监督员仅可读取存在 DISPUTED 或本人已投监督票的同一订单资料，允许回看首轮问题与旧版成果；不开放其他订单、原始输入文件或未列入验收清单的成果 |
| `POST /reviews/{review_id}/votes` | 传 round、artifact_manifest_hash、decision、comment。反对票可附 rejected_artifact_ids，仅限本轮清单内的成果编号。身份由签名确定，监督员仅在 DISPUTED 时投票 |
| `GET /orders/{order_id}/settlement` | 查询分账结果。合约自动结算或退款，前端无手动划款入口 |


### 账户、服务与查询

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/auth/login`、`/auth/logout` | 使用 username、password 登录，或退出会话 |
| GET | `/auth/me`、`/organizations`、`/organizations/{org_id}` | 查询当前用户、组织列表或详情 |
| GET | `/agents`、`/agents/{agent_id}`、`/agents/{agent_id}/history` | 按能力筛选、查看智能体及服务历史 |
| POST | `/agents` | 传 name、description、capabilities、service_key、price，组织来自登录身份。同组织 service_key 已登记或有未决注册时拒绝重复创建；原键重放继续回查 |
| PATCH | `/agents/{agent_id}`、`/agents/{agent_id}/price` | 前者仅更新链下介绍，后者须签名，调价只影响新订单 |
| GET | `/tasks`、`/tasks/{task_id}` | 任务列表与详情。返工尚未受理时可返回 `revision_wait`，包含 `code`（`CONFLICT` 表示调度冲突，`UNCONFIRMED` 表示尚未确认）、`since`（首次记录时间）和 `checked_at`（最近核验时间）。受理后该字段为空或省略 |
| GET | `/tasks/{task_id}/subtasks`、`/tasks/{task_id}/artifacts`、`/tasks/{task_id}/trace` | 子任务、成果及交易时间线 |
| GET | `/files/{file_id}`、`/files/{file_id}/download` | 查询元数据或下载授权文件 |
| POST | `/evidence/verify` | 提交 artifact_id、version 和文件，返回两份摘要及 matched |
| GET | `/reviews`、`/reviews/{review_id}/ai-report`、`/reviews/{review_id}/votes` | 验收列表、AI 报告和投票记录 |
| GET | `/wallet`、`/wallet/transactions`、`/wallet/escrows` | 当前身份余额、已确认流水及未释放托管。列表支持 cursor、limit。买家查本人账户，提供方查组织收益；提供方无托管明细，返回空列表 |
| GET | `/blockchain/overview`、`/blockchain/blocks/{number}`、`/blockchain/transactions/{tx_id}` | 网络概览、区块与交易状态。交易查询要求 `tx_id` 为 64 位小写十六进制字符，格式不合法时返回 HTTP 422 |

`GET /reviews` 按 `created_at DESC, review_id DESC` 返回，游标沿用相同顺序且必须属于当前用户可读范围；无效游标返回 422。验收中心不按状态重新排序。

`GET /wallet/transactions` 按入账时间 `created_at` 倒序排列，时间相同再按 `id` 倒序稳定排序。`cursor` 仍为上一页最后一条记录的 id，后端以其时间和编号共同定位下一页；游标必须是当前账户可见且交易 VALID 的流水，不存在或无权限的游标统一返回 422。不按 UUID 的字典序表示发生先后，也不改写原记录时间。

## 3. 智能体服务接口

### 组织登记目录

`GET /internal/agent-bindings` 由 Org2、Org3 服务调用，返回 `items`、`next_cursor=null`。每项包含 `agent_id`、`org_id`、`service_key`、`name`、`capabilities`、`price`、`registration_tx_id`。仅返回本组织注册交易已确认 VALID 且组织有效的记录。

使用 Bearer 服务凭证，后端通过 `ORG2_CALLER_TOKEN` 或 `ORG3_AGENTS_TOKEN` 确定组织，普通用户 JWT 无权调用。服务按标识自动关联执行器，启动及每 5 秒刷新编号和报价，不直接访问平台数据库。固定标识与可用状态说明见 [自动关联设计](04-平台集成联调.md#智能体注册后自动关联)。

### 规划与执行（8001、8102、8103）

| 目标 | 方法与路径 | 请求或结果 |
|---|---|---|
| 调度服务 | `POST /plans` | task_id、plan_id、task_revision、description、requirements、input_files |
| 调度服务 | `GET /plans/{plan_id}` | 查询规划结果 |
| 调度服务 | `POST /executions` | execution_id、task_id、plan_id、order_id、round、escrow_tx_id、锁定方案、输入文件描述及授权。校验 plan_hash 与有效订单一致 |
| 调度服务 | `POST /executions/{execution_id}/retry` | round、subtask_id、reason。首次失败交易有效且订单仍可执行时，仅重试失败项。沿用根执行和轮次，更换子执行 ID 和幂等键，attempt 改为 2 |
| 调度服务 | `POST /executions/{execution_id}/revise` | round、subtask_id、reason、review_id。多项修改可用非空数组 subtask_ids 代替 subtask_id，两者只传一个。调度器合并受影响项和后继，复用未变成果。首轮验收未通过后创建新根执行，round 为 2，attempt 从 1 开始 |
| Org2、Org3 | `GET /agents`、`GET /agents/{agent_id}` | 查询能力与可用状态 |
| Org2、Org3 | `POST /agents/{agent_id}/evaluate` | 传 task_id、subtask_id、required_capability、input_format、description。返回 agent_id、subtask_id、accepted、quoted_price、reason，拒单不收费 |
| Org2、Org3 | `POST /agents/{agent_id}/execute` | 传 task_id、plan_id、order_id、subtask_id、execution_id、parent_execution_id、input_files、requirements、round、attempt 及授权 |
| 调度或组织服务 | `GET /executions/{execution_id}` | 查询执行状态、outputs、metrics 及失败原因。执行组织签署失败记录后返回 failure_tx_id |

规划和执行异步返回 202。规划与评审使用完整文件描述，子执行的 input_files 只传文件 ID 数组。组织服务通过后端 `POST /files` 上传成果，必填 task_id、execution_id、version、kind（见第 6 节交付类型），重做时附原 artifact_id。返回 file_id、artifact_id、sha256。禁止传入本地路径。

执行请求登记后保存原派发参数。恢复时先按原 execution_id 查询，只有明确返回 404 才沿用原编号、原业务参数和原幂等键补发；超时或未知结果继续查询。该规则只用于调度和计算请求，链上资金与投票仍按业务键核验，不据此重复提交。首次有效失败由调度器自动重试一次，后端在首轮有效拒绝后自动发起免费重做及第二轮验收。

### 独立评审（8104）

全部必交成果存证有效且验收轮次已上链后，后端调用 Org4。

- `POST /reviews` 提交 review_id、order_id、task_id、round、description、requirements、requirements_hash、input_files、manifest、artifact_manifest_hash 和清单对应的 file_id 映射，返回 202。
- 旧 MULTI_V1 轮次：`GET /reviews/{review_id}` 获取 Org4 投票前生成的报告原文。后端核实同轮 AI 票有效后，比对原文的 SHA-256 与链上 report_hash，一致时归档到 reviews.ai_report_file_id 并附 vote_tx_id，摘要不符则拒绝。新 BUYER_V1 只返回 reference_only 参考意见，不要求 AI 票、不宣称意见已存证，见文末规则。

## 4. 区块链网关

写请求由对应身份签名。网关返回 business_id、tx_id、validation_status、block_number。交易状态为 PENDING、VALID、INVALID 或 UNKNOWN。超时后按业务键和已知交易号回查，不重复扣款，不计执行失败。

| 方法与路径 | 合约操作 | 写入字段或查询用途 |
|---|---|---|
| `POST /agents`、`PATCH /agents/{id}/price` | RegisterAgent、UpdateAgentPrice | 注册或更新本组织报价 |
| `POST /orders` | CreateOrderAndEscrow | 后端补齐 order_id、task_id、task_revision、plan_id、input_hashes、requirements_hash、items、total_amount、plan_hash。买家身份来自签名 |
| `POST /orders/{id}/evidence` | SubmitEvidence | round、subtask_id、agent_id、artifact_id、version、sha256、kind |
| `POST /evidence/verify` | VerifyEvidence | 核对指定版本摘要 |
| `POST /orders/{id}/failure` | RecordFailure | 仅执行组织可提交 round、subtask_id、attempt、execution_id、error_code |
| `POST /orders/{id}/reviews` | StartReview | review_id、round、manifest、artifact_manifest_hash。按已购子任务核验必交类型、签名组织、智能体、版本和摘要，拒绝缺项、重复或未购项 |
| `POST /reviews/{id}/votes` | SubmitVote | round、artifact_manifest_hash、decision。反对票可附 rejected_artifact_ids。AI 票必填 score 和 report_hash，完整报告留在链下 |
| `GET /agents/{id}`、`GET /wallets/{id}` | GetAgent、GetWallet | 查智能体或账户 |
| `GET /orders/{id}`、`GET /orders/{id}/history` | GetOrder、GetOrderHistory | 查订单及历史 |
| `GET /reviews/{id}`、`GET /orders/{id}/settlement` | GetReview、GetSettlement | 查票据或分账 |
| `GET /overview`、`GET /blocks/{number}`、`GET /transactions/{tx_id}` | 账本查询 | 网络概览、区块、交易有效性 |

订单历史按 tx_id 去重，保留同笔交易的全部动作。例如末票与分账共用一个交易 ID，时间线展示两项，流水按账户和类型区分。退款原因仅限 EXECUTION_FAILED 或 REVIEW_REJECTED，分别表示同轮同一必需子任务重试后仍失败、免费重做后第二轮验收仍被拒。

验收查询须保留链上 `votes` 数组，无票时返回真实空数组。每票包含 round、voter_id、role、decision、tx_id，可附 comment 和 rejected_artifact_ids；AI 票还包含 score、report_hash。网关校验轮次、角色唯一性和字段格式后返回，后端另核验交易有效性。不得在响应适配时遗漏票据或补造通过票。

### 交易回查

有 tx_id 时先查交易有效性。缺少交易号时按下表查询已生效的业务状态。未查到记录不能直接推断提交失败，保留 UNKNOWN 等待确认。

| 业务 | 网关查询路径（GET） |
|---|---|
| 注册、托管、结算 | `/agents/{id}`、`/orders/{id}`、`/orders/{id}/settlement` |
| 仅有任务编号 | `/tasks/{task_id}/order`，通过任务唯一索引查订单 |
| 成果版本 | `/orders/{id}/evidence/{artifact_id}/{version}` |
| 失败记录 | `/orders/{id}/failures/{round}/{subtask_id}/{attempt}` |
| 验收与投票 | `/reviews/{id}`，核对轮次、清单摘要和投票身份 |

上述路径为接口设计，三个按任务、成果版本和失败次数查询的路径需由网关与链码组共同实现。初始化由部署脚本调用受限链码方法，不开放公共 HTTP 接口。

## 5. 执行事件与断线恢复

1. **事件上报**　调度服务调用后端 `POST /internal/execution-events`，提交 event_id、task_id、execution_id、event_type、occurred_at、payload。规划阶段可省略 execution_id。后端核验来源，按 event_id 去重，分配任务内递增的 seq 并保存。

若后端回查已确认子执行完成，随后收到该执行的 AGENT_COMPLETED 补报，核对任务及分工字段后返回已有完成日志的 seq，不重复登记完成或推进状态。补报 event_id 与请求内容仍按全局编号和幂等键校验，改变内容或引用其他任务、分工时返回 409。
2. **执行登记**　调度服务先上报 AGENT_STARTED，包含子执行 ID、parent_execution_id、subtask_id、agent_id、round、attempt。后端确认保存后再派发子任务。漏报结果通过执行查询接口核实。
3. **订阅与补查**　前端携带会话订阅 `/api/v1/ws/tasks/{task_id}`，仅接收对外可见的状态、耗时与成果引用。断线或序号缺失时调用 `GET /tasks/{task_id}/logs?after_seq=N`，按 seq 升序分页，按 event_id 去重。

| 阶段 | 事件类型 |
|---|---|
| 规划与托管 | TASK_PLANNING、AGENT_ACCEPTED、PLAN_CREATED、ORDER_ESCROWED |
| 任务执行 | EXECUTION_STARTED、AGENT_STARTED、AGENT_PROGRESS、AGENT_COMPLETED、AGENT_FAILED |
| 交付与验收 | ARTIFACT_CREATED、EVIDENCE_COMMITTED、AI_REVIEW_COMPLETED、VOTE_SUBMITTED |
| 订单结束 | ORDER_SETTLED、ORDER_REFUNDED、TASK_COMPLETED |

AGENT_FAILED 附 subtask_id、round、attempt 和已知的 failure_tx_id。链上成功事件仅由后端核实 VALID 后发布。ORDER_REFUNDED 附 order_id、total_amount、refund_reason、refund_tx_id。

## 6. 联调样例

以下文件为请求体或响应中的 data，不含请求头。验收结果、金额和交易均为示例。调用方应使用服务实际返回的标识。

| 场景 | 样例 |
|---|---|
| 发起任务 | [创建任务](examples/create_task_request.json)、[注册智能体](examples/agent_register_request.json)、[确认订单](examples/confirm_order_request.json) |
| 调度 | [接单判断](examples/evaluate_request.json)、[执行子任务](examples/execute_request.json)、[开始事件](examples/execution_event.json) |
| 验收与退款 | [买家投票](examples/vote_request.json)、[另一笔订单的退款结果](examples/refund.json) |

[AI 评审计分](03-联盟链与多智能体协作设计.md#ai-评审计分) · [共用摘要与核验](04-数据库及链上数据结构设计.md#共用摘要与核验)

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

验收标准直接使用方案中的 requirements；不生成 acceptance 模板。AI 参考意见包含 requirement_reviews，每项为 requirement、verdict（PASS / FAIL / UNKNOWN）、explanation 和 artifact_ids。total_score 仅保留报告与旧协议兼容，页面不展示固定五维评分。

验收查询返回 `review_policy`：BUYER_V1 为新规则，MULTI_V1/旧记录字段缺失为原多方规则。BUYER_V1 买家同意立即结算；首轮拒绝免费重做，第二轮拒绝进入 DISPUTED，由监督员同意结算或拒绝退款。新规则不能接收 AI 票。旧轮次和旧轮次的第二轮继续按原规则处理，不重算历史。

`POST /reviews/{review_id}/ai-advice`：本单买家可为 OPEN / DISPUTED 且订单 REVIEWING 的 BUYER_V1 轮次按需请求参考意见；复用原评审请求、文件授权和作业幂等键，不自动派发、不增加资金票。`GET /reviews/{review_id}/ai-report` 在新规则下核对开启交易有效、报告的轮次/清单和服务保存的摘要，返回 `reference_only=true`，不要求 AI 投票也不宣称报告已链上存证。旧规则继续按 AI 票的 report_hash 校验归档。

AI 评审未确认时，`GET /reviews/{review_id}/ai-report` 返回 409，message 说明当前待处理原因；前端保留具体说明。格式错误最多自动纠正两次（含首次共三次），耗尽后持久暂停自动模型调用，订单继续托管，不视为业务拒绝。

`POST /reviews/{review_id}/ai-retry`：仅订单所属买家可调用，仅允许 OPEN / DISPUTED 且订单 REVIEWING 的验收。解除格式重试耗尽暂停后，使用原验收请求和幂等键重新派发，不新增轮次、不覆盖报告或票。运行中、非格式暂停或已投票的评审拒绝恢复。内部对应 `POST /reviews/{review_id}/retry` 仅由已认证平台服务访问。每次买家明确恢复最多再尝试三次，不自动无限调用。

智能体下架接口：POST /agents/{agent_id}/retire，请求体 {}，提供方身份和幂等键必填。只能下架本组织服务，关联未结束订单（含托管待确认）或服务变更未决时拒绝。202 为待确认，仅在 RetireAgent 交易 VALID 后更新 RETIRED。同类服务可重新注册，使用新编号；原订单、成果与登记历史保留。明确未提交的业务拒绝返回 REJECTED（HTTP 409），不伪造交易号；超时保持 UNKNOWN 回查。
