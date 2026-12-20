# 06 对接契约 v1

本文件是 06 的本地实现契约，补充项目文档 03/04/05。新增身份属性、辅助键、请求回执及 07 内部接口需要 05/07/04 按本契约接入；目前未修改他们的模块，也不代表已完成团队联合联调。

## 1. 05：调用、身份与交易结果

唯一合约名 `TrustAgentContract`。所有写方法的参数固定为两个字符串：`payload_json`、`idempotency_key`。所有查询方法接收一个 `query_json` 字符串（原有 GetCallerMSP 不带参数）。HTTP 路径参数由网关合入 JSON，头部 Idempotency-Key 原样传入第二参数。JSON 字段沿用 snake_case。

凭证必须具有 `trustagent.actor_id` 和 `trustagent.role`；MSP 通过链码固定表映射，不能从请求声明身份。

| MSP / org_id | 允许角色 | 06 权限 |
|---|---|---|
| Org1MSP / ORG-001 | CLIENT | 创建与查询本人订单，提交本人的买家票 |
| Org1MSP / ORG-001 | PLATFORM_SERVICE | 查询订单，调用 StartReview |
| Org2MSP / ORG-002、Org3MSP / ORG-003 | PROVIDER | 登记/调价本组织服务，查询参与订单 |
| Org2MSP / ORG-002、Org3MSP / ORG-003 | ORG_SERVICE | 提交本组织子任务成果/失败，查询参与订单 |
| Org4MSP / ORG-004 | AI_REVIEWER、SUPERVISOR | 查询验收，调用 SubmitVote，由 07 按本轮授权核验身份 |
| Org4MSP / ORG-004 | INITIALIZER | 仅可通过离线管理流程调用 InitializeFinance，不开放公共 HTTP |

角色缺失、未知组织或不匹配的组织角色直接拒绝，不回退为通用管理员。PROVIDER 对应后端组织服务管理用户，ORG_SERVICE 使用独立执行凭证。业务 ID 由原创建方生成并传递；不要求示例使用 UUID，但格式限制为 ASCII 字母/数字开头，后续可含 `_ . -`，总长 1–64。禁止 `/` 和控制符。幂等键最长 128 字符，以摘要作为账本键后缀。

### 写接口

| 方法 | payload 字段 | 返回 result |
|---|---|---|
| InitializeFinance | ai_reviewer_id、supervisor_id | 首次初始化交易号与授权投票身份。仅 Org4 INITIALIZER 可调用，重复执行不重置余额 |
| RegisterAgent | agent_id、name、capabilities、price；可选 org_id、description、service_key | Agent |
| UpdateAgentPrice | agent_id、price；可选 org_id | 调价后的 Agent |
| CreateOrderAndEscrow | order_id、task_id、task_revision、plan_id、requirements_hash、plan_hash、input_hashes、items、total_amount | 已托管 Order |
| SubmitEvidence | order_id、round、subtask_id、agent_id、artifact_id、version、sha256、kind | Evidence |
| RecordFailure | order_id、round、subtask_id、attempt、execution_id、error_code | Failure；若第二次失败，订单在同交易中退款 |
| StartReview | order_id、review_id、round、manifest、artifact_manifest_hash | 锁定的完整 Review |
| SubmitVote | review_id、round、artifact_manifest_hash、decision，可附 comment；反对票可附 rejected_artifact_ids，AI 票需 score、report_hash | 07 更新后的完整 Review |

CreateOrderAndEscrow 的 `user_id` 来自 CLIENT 的 actor_id，请求不传 user_id。其 items 每项必须精确包含 subtask_id、agent_id、org_id、capability、price、dependencies。不得传请求自报的角色、签名人、owner_msp 或本地文件路径。额外字段会报 INVALID_ARGUMENT。

写调用成功返回 JSON 字符串，解码为：

```typescript
interface Receipt {
  actor_id: string
  owner_msp: string
  operation: string
  request_hash: string
  business_id: string // 初始化固定为 FINANCE_INITIALIZED；注册及调价取 agent_id，验收及投票取 review_id，其他取 order_id
  tx_id: string       // 原业务操作的交易号
  created_at: string  // 交易提案时间，UTC；不用于自动超时退款
  result: unknown    // 操作当时的快照，当前状态应调用 GetOrder/GetAgent
}
```

链码不返回 VALID 或 block_number。网关负责核验提交结果，再组装文档 05 的 HTTP 外层。重放可能返回原交易号而不是本次提交号，必须区分提交追踪号与业务回执号，不得把新号覆盖到原 escrow_tx_id/evidence.tx_id/refund_tx_id。

请求去重按 MSP、actor_id、操作、幂等键隔离。注册、订单创建、成果版本和失败记录另有业务唯一回执；换键重放相同请求返回原结果，保存新键别名但不重新执行业务、不发重复成功动作。同键或同业务标识改参数为 CONFLICT。调价仅按请求键去重，不能以当前价格相同推断历史请求成功。

### 查询接口

| 方法 | query_json 字段 | 结果与建议 HTTP 映射 |
|---|---|---|
| GetAgent | agent_id | Agent；GET /agents/{id} |
| GetOrder | order_id | 当前 Order；GET /orders/{id} |
| GetOrderByTask | task_id | 当前 Order；GET /tasks/{task_id}/order |
| GetEvidence | order_id、artifact_id、version | Evidence；GET /orders/{id}/evidence/{artifact_id}/{version} |
| VerifyEvidence | order_id、artifact_id、version、sha256 | order_id、artifact_id、version、stored_sha256、submitted_sha256、matched、tx_id |
| GetFailure | order_id、round、subtask_id、attempt | Failure；GET /orders/{id}/failures/{round}/{subtask_id}/{attempt} |
| GetRequestReceipt | operation、idempotency_key | 当前签名主体的原回执；供网关内部恢复使用 |
| GetOrderHistory | order_id；可选 cursor、limit | items、next_cursor；GET /orders/{id}/history |
| GetReview | review_id | 完整验收记录；GET /reviews/{id} |
| GetSettlement | order_id | 完整结算记录；GET /orders/{id}/settlement。沿用订单读取权限，未结算返回 NOT_FOUND |
| GetWallet | wallet_id | 完整 Wallet；GET /wallets/{id}。买家仅查本人，Org2/Org3 服务身份仅查本组织钱包 |

查询都不写状态、不产生事件。记录不存在返回 NOT_FOUND；这不证明未知交易提交失败。订单查询仅开放给本人买家、参与组织、平台及 Org4 评审/监督。GetAgent 允许已识别身份查询。GetRequestReceipt 必须使用原业务主体身份查询，平台身份不能冒充买家回查请求回执；平台仍可通过任务索引查询订单。

历史分页默认 50、最大 100，cursor 是上一页末条 tx_id。按账本键顺序返回，不承诺按区块时间排序；05 可补全区块信息后展示时间线。每项的 actions 保留该笔交易全部动作。不得展开后再次按 tx_id 删除其中的退款等动作。

## 2. 07：内部调用与共享模型

06 维护 StartReview、SubmitVote 的公开入口、GetReview 的订单权限检查和索引查询。07 实现 `ports/review.ts` 定义的两个方法，作为构造函数的第二个参数注入。资金端口保留在第一个参数。正式验收需接入 07 的业务实现。

开启验收的业务回执按 order_id 和 round 去重。投票回执按 review_id、round、签名 MSP 和 actor_id 去重。同一签名主体按原参数重试可以恢复原回执，变更参数返回 CONFLICT。07 仍须检查每轮同身份、同角色各限一票。06 按原始写请求计算 request_hash，再向 07 传递规范化清单。

07 在 `startReview(session, input)` 内调用 validateManifest，核验订单状态，并在同一 session 暂存 Review、唯一索引和 Order。Review 保存完整清单、authorized_voters 和 votes。买家来自订单，AI 和监督员来自受限初始化时的账本配置。07 在 `submitVote(session, input)` 内核对授权、AI 票据和当前验收状态，暂存票据与资金终态。两个方法均返回完整资产，06 核对返回值与同一 session 中的账本记录，将完整对象写入原操作回执。

06 的 GetReview 和新投票通过 REVIEW_ID 定位 Review。未知 ID 返回 NOT_FOUND；索引格式错误、指向缺失资产或 ID、轮次、订单不一致时返回 INTEGRATION_ERROR。GetReview 应用 GetOrder 的读取权限。

07 已实现 `ports/finance.ts` 的 FinancePort，并将 TrustAgentContract 构造函数默认端口接入真实资金与验收服务。可注入构造参数仍供单测使用；Fabric 部署通过唯一导出的合约类加载。GetWallet 已按持有人本人或本组织身份接入，平台服务代查范围仍待 04/05/07 确认。受限初始化入口暂采用 `InitializeFinance(payload_json, idempotency_key)`，payload 仅含 `ai_reviewer_id`、`supervisor_id`；05 需核对交易名、参数及 Org4 证书上的 `trustagent.actor_id`、`trustagent.role=INITIALIZER`。相同身份换键重试返回原回执；更换初始化证书后，同配置可再次调用但不会重置钱包或授权身份；配置不符返回 CONFLICT。该方法只供离线部署脚本调用，网关不映射公共 HTTP。当前结算记录按 `SETTLEMENT/{order_id}` 保存，`settlement_id` 暂取全局唯一的 `order_id`，该对外编号规则须由 01、04、05 确认后同步公共文档及网关。

| 函数 | 必须满足的条件 |
|---|---|
| escrow(session, order) | 校验买家钱包及余额，在同一 session 中冻结；修改传入 order，使 escrow_amount=total_amount、escrow_tx_id=session.tx_id、status=ESCROWED |
| refund(session, order, reason) | 读取当前托管状态，恰好全额退款一次；修改 order 为 REFUNDED、escrow_amount=0、refund_reason=reason、refund_tx_id=session.tx_id，保留原 total_amount，不得有 settlement_tx_id |

全部资金、流水写入必须通过传入的 LedgerSession；不得通过 HTTP、其他 Fabric 提交或数据库完成。函数出错必须抛异常。06 在两处检查后置条件，并负责最终保存 Order 和统一 flush。06 调用资金端口时已经校验买家/执行组织及业务状态；07 内部 refund 不应再要求执行组织具有人工提款角色。

06 建单和失败记录分别登记建单、托管、失败及退款动作。07 使用 session.action 追加验收、末票和对应资金动作，06 的交易执行器在写入回执后统一 flush 一次。

LedgerSession 的 get/must/put/action 共享当前交易缓存和待写集。读取可见本 session 的暂存值，底层 Fabric getState 不具备这种保证。每个公开交易只建立一个 session，业务函数都使用同一实例；所有检查完成才 flush。不得捕获业务异常后返回成功。

### 成果清单与重做

- `validateManifest(session, order, manifest, expectedHash)` 返回 `{ manifest, artifact_manifest_hash, evidence }`，只读，不创建 Review、不计票。
- manifest 输入每项只含 artifact_id、version、sha256。函数排序、复算摘要、按已购类型检查恰好一份交付，验证签名组织、智能体、版本和摘要，并读取子任务执行键用于并发保护。
- `computeRedoSubtasks(order, validatedEvidence, votes)` 的第二参数是校验后、已锁定清单对应的 Evidence 数组，不是只有三个字段的原始 manifest。它返回反对票标记项及依赖后继；反对票均未标记时返回全部已购项。多数判定、票据校验仍由 07 负责。
- Order 新增 current_round（初始 1）、redo_subtask_ids（初始空数组），并补齐可选 settlement_tx_id。这些字段不参与 plan_hash。
- 07 开启验收时必须将精确 manifest 存入 REVIEW/{order_id}/{round}，同时保存 order_id、review_id、round、status、artifact_manifest_hash，满足共享 ReviewSnapshot 类型。否则无法核验第二轮的旧版本引用。
- 07 在首轮最终拒绝交易中设置 status=REVISING、current_round=2、redo_subtask_ids；重做时不再托管。未重做项引用第一轮清单的精确版本；重做项必须沿用 artifact_id 并提交第二轮更高版本。
- StartReview 成功后在同一交易设置 REVIEWING，冻结清单。07 必须在投票时核验 round 和 artifact_manifest_hash；06 不实现任何投票算法。

同一子任务的 SubmitEvidence 和 RecordFailure 共用 DELIVERY 键。StartReview 调用 validateManifest 后写 Order，和并发交付之间建立读写冲突；冲突交易只能在查询有效状态后处理，不能将模拟执行成功视为提交成功。

## 3. 03/04/08：摘要、状态与文件

- 03/04 校验任务发布者、当前任务版本、最新方案和实时服务状态。链码校验买家签名、任务唯一性、已登记服务和锁定快照，不从链下数据库猜测事实。
- 订单快照摘要与现有 backend/app/domain/plans.py 的字段选择一致，items、dependencies、input_hashes 保留原顺序。request_hash 是整个写 payload 的规范 JSON 摘要，与 plan_hash 分开。
- 注册 payload 的 description、service_key 会计入 request_hash，以兼容后端 Registry/Verification；不保存为 Agent 状态字段，但签名交易参数本身仍包含传入内容。
- 04 对文件原始字节计算 SHA-256，不改换行、不先解析 CSV/PDF。链码 VerifyEvidence 仅比较摘要，不验证业务内容质量。现有后端按 artifact_id/version 上传核验文件时，由 04 查找并补齐 order_id。
- 06 限定五种 capability 和六种 kind，见 common/validation.ts。链上 Agent.status 目前是登记时 AVAILABLE；运行时忙碌或离线仍由 04 探测。
- 一个 `(order_id, subtask_id, kind)` 永久绑定一个 artifact_id；版本从 1 连续递增，同版本不可覆盖。后端上传重做文件必须沿用原 artifact_id。
- 同轮某子任务所有必交 kind 存证完成后，不再接受该子任务的新失败；只上传部分成果时仍可记录已确认的执行失败。SubmitEvidence 的现有协议没有 execution_id，具体执行与文件的对应关系继续由 04/08 在链下维护。
- error_code 只接受最长 64 位大写字母、数字、下划线形式的已确认执行错误（如 EXECUTION_ERROR、TOOL_ERROR）。包含 TIMEOUT、UNKNOWN、PENDING、UNAVAILABLE 的代码拒绝计数。不能将 HTTP/模型超时直接转换为失败记录。
- 只有首次失败交易 VALID 后才启动第二次尝试；第二次使用新 execution_id 和幂等键。失败次数以链上记录为准，不以内存计数为准。
- 后端仅在 VALID 后使用回执、GetOrder 等更新副本。UNKNOWN/PENDING 继续回查原业务键；未查到不能立即生成新订单。

## 4. 辅助键与事件

文档既有 AGENT、ORDER、TASK、EVIDENCE、FAILURE 键保持不变。新增辅助键：

| 键 | 用途 |
|---|---|
| REQUEST/{msp}/{actor_id}/{operation}/{key_hash} | 请求回执及换键重放别名 |
| COMMAND/{operation}/{business_identity_hash} | 不可重复业务的原回执；不用于调价 |
| ARTIFACT/{artifact_id} | 成果全局归属与最新版本 |
| SLOT/{order_id}/{subtask_id}/{kind} | 必交类型固定成果 ID |
| DELIVERY/{order_id}/{round}/{subtask_id} | 当轮各类型成果引用及失败次数；并发保护 |
| FAILURE_EXECUTION/{execution_id} | 已用于失败记录的执行编号，防止跨项复用 |
| HISTORY/{order_id}/{tx_id} | 订单交易的全部动作 |
| REVIEW_ID/{review_id} | 07 在 StartReview 中原子创建的索引，值为 {order_id, round}，指向 REVIEW/{order_id}/{round} |

Evidence、Failure 追加 tx_id、created_at。REQUEST/COMMAND 保存的是操作时的结果快照；历史不可用当前状态重新拼造。

每笔有业务变化的交易仅发送一次 `TrustAgentActions` 事件，内容 `{tx_id, actions:[{type, order_id?, data}]}`。注册/调价动作无 order_id。06 动作名为 AGENT_REGISTERED、AGENT_PRICE_UPDATED、ORDER_CREATED、ORDER_ESCROWED、EVIDENCE_COMMITTED、EXECUTION_FAILURE_RECORDED、ORDER_REFUNDED。这是链码事件封装，04 仍在核验 VALID 后转换为现有平台事件，不直接当作 WebSocket 进度。

## 5. 错误与输入界限

错误 message 是 JSON：`{"error":"CONFLICT","message":"中文说明"}`。网关解析稳定 error 标识，不依赖中文文案；Fabric SDK 可能在外层包装错误，应保留其原始 cause/message 供适配处理。

| error | HTTP 建议 | 处理 |
|---|---|---|
| INVALID_ARGUMENT | 400 / 422 | 修正格式、字段或业务参数 |
| FORBIDDEN | 403 | 修正签名主体及权限 |
| NOT_FOUND | 404 | 业务未查到；未决交易仍需回查 |
| CONFLICT、PRICE_CHANGED | 409 | 原请求重放或重新报价，不静默换 ID |
| INVALID_STATE、HASH_MISMATCH | 422 | 核验状态、轮次和摘要 |
| DEPENDENCY_UNAVAILABLE | 503 | 接入 07；不写部分结果 |
| INTEGRATION_ERROR | 500 | 检查共享模型、07 后置条件；该交易不能生效 |

HTTP 外层数字业务码继续由 05/04 按现有 1xxx–9xxx 体系分配。JSON 最大 256 KiB、嵌套最多 32 层；订单最多 100 子任务/100 输入哈希，清单最多 200 项。数值只能是安全整数，金额非负，摘要小写。历史查询与文件下载的权限不互相替代。

## 6. 联调顺序与未完成边界

1. 05 配置身份属性，部署当前链码，验证注册、查询、越权拒绝和错误映射。
2. 07 接入 FinancePort，使用独立测试账本验证建单与冻结的原子性、二次失败与退款的原子性。
3. 07 实现 ReviewPort 并复用清单辅助函数，验证混合版本清单、投票与资金终态。当前金额基线允许零金额托管，但拒绝零金额结算和退款；零额订单策略须由 01/07 在真实资金接入前统一。
4. 04 对齐回执 request_hash、补齐文件核验 order_id，完成交易丢失响应和重启恢复。
5. 真实网络记录 tx_id、VALID、block_number 和余额，再进行整体演示。现有本地测试数据均不能作为真实链上证据。

当前没有历史业务数据迁移。若后续发现已部署订单缺少 current_round 等字段，先由 06/07 提供显式兼容或迁移，不删除账本、不默认把未知状态解释为可执行。
