# 03 后端开发与联调

在仓库根目录按[统一部署与测试指南](../docs/本地部署与完整联调复现指南.md)创建虚拟环境，用 PostgreSQL 17 空库演示。复制 `.env.example` 为 `.env`，填写本机的 `POSTGRES_PASSWORD`、`JWT_SECRET`（至少 32 个随机字节）和 `DEMO_PASSWORD`（12 至 256 个字符），三者分开设置。正式实例不要导入演示账号或样例服务。

## 初始化与复现

下面是 Windows PowerShell 命令。Linux 把解释器路径换为 `.venv/bin/python`。首次运行前设置独立的数据库名和空闲端口，保留已有数据卷。

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements.txt -r requirements-backend-test.txt
docker compose -p trustagent03 up -d --wait postgres
& $py -m alembic upgrade head
& $py -m alembic current
& $py -m alembic check
& $py -m database.seeds.demo --catalog
& $py -m pytest -q -s tests/backend/test_demo.py
& $py -m pytest -q tests/backend
& $py dev.py backend
```

- 种子按业务 ID 跳过已有行，重复运行不会轮换密码或更改服务报价。买家为 `buyer1`、`buyer2`，提供方为 `provider2`、`provider3`，监督员为 `supervisor`。买家钱包标识沿用 USR-001 和 USR-002，收益账户使用组织编号。钱包创建与余额初始化由链组完成。
- 去掉 `--catalog` 可只初始化组织和账号。五个目录样例仅供独立开发，保留空注册交易号。与链组联调使用单独的库和实际有效交易。
- 测试使用当前连接创建随机、独立的 PostgreSQL schema 并执行两次迁移，需创建 schema 权限。测试结束会删除该临时 schema。演示以 TestClient 调用真实后端，通过 04 文件接口上传仓库合成 CSV，校验摘要，创建任务后回查文件的 `task_id`。演示仍模拟服务复核，按 08 样例返回分工，输出各编号、五项价格和权限检查结果。没有向 Fabric 发送交易。
- 查看接口使用启动后的 `/docs`。登录向 `POST /api/v1/auth/login` 传 `username`、`password`，用返回的 `data.access_token` 做 Bearer 认证。会话有效期一小时，退出撤销当前会话。所有写请求包括登录都带 `Idempotency-Key`，独立操作使用新键，原请求重放沿用原键，另用 `X-Request-ID` 追踪单次请求。
- 每次写请求只能携带一个 `Idempotency-Key` 请求头。名称不区分大小写，重复发送同值或不同值都返回 HTTP 400、业务码 4000，文件上传和内部事件同样适用。需要重试时另发请求，每次只带一个原键。
- 普通写请求与网关共用幂等键规则 `^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$`，例如 `order-1` 或 UUID。入口拒绝 `order:1` 等非法键（422/9002），避免订单先受理后无法上链。仅 `POST /files` 兼容 Org2 已有的 `<execution_id>:upload:<kind>`，要求子执行凭证、编号和成果类型匹配，且只限清洗表、变更记录或分析结果。此键不会转发到网关。

## 新增接口与写用例

- 业务接口使用 `api.common.PolicyRouter`。路由装饰器写在最上面，下一行可用 `@require_roles("CLIENT")` 限制角色，多角色满足其一即可。省略权限装饰器时仍需登录。只有登录接口使用 `@public`。需要身份的函数声明 `actor: CurrentActor`，与权限检查共用本次请求的认证结果。服务层仍须校验资源归属。
- 在 `core/wiring.py` 使用 `@service` 定义工厂。内部参数 `uow` 由装饰器提供，外部继续使用无参的 `get_tasks()` 等工厂。路由通过 `Annotated[Tasks, Depends(get_tasks)]` 注入，测试仍可用原工厂作为 `dependency_overrides` 的键。
- 同步写用例最外层使用 `@audit("task.edit")` 等固定操作名。每个独立数据库阶段由 `@transactional` 管理，工作单元在 `self` 之后注入，调用方无需传入。完成鉴权、归属校验和必要的行锁后，用 `@idempotent` 包裹内部写操作，复用当前工作单元。回执和业务数据一起提交或回滚。详见 [Tasks.edit](app/services/tasks.py)。
- 登录先验密，再重放签发信息。登记、调价和订单确认分阶段处理，网关调用在事务外进行。禁止给整个跨服务流程套一层数据库事务或自动重试。内部链上结果仍以交易号、状态及行锁去重。
- HTTP 中间件复用 `X-Request-ID`，与审计日志关联。日志仅记录路由或操作名、可用的主体和业务编号、执行结果与耗时，忽略请求体、查询串、令牌、幂等键和异常原文。审计在事务退出后记录，不能作为链上交易成功的依据。

在仓库根目录可独立运行以下标准库测试，数据库与外部服务由内存替身隔离。

```sh
python -m unittest discover -s tests/backend -p "test_transaction_boundaries.py"
python -m unittest discover -s tests/backend -p "test_audit.py"
```

安装后端测试依赖后，使用 `python -m pytest -q tests/backend` 同时验证 HTTP 权限、请求关联、依赖注入和真实数据库事务。

## 跨组接口

| 负责人 | 接入方式 |
| --- | --- |
| 01、04、08 | 规划受理后按原 `task_id`、`plan_id`、`task_revision` 调度。04 核验来源后调用 `get_plans().save(task_id, plan_id, task_revision, subtasks, total_amount=..., plan_hash=...)`。方法按当前任务重算摘要。传入总额和摘要时会交叉校验。 |
| 04、08 | 每项按 [plan.json](../docs/examples/plan.json) **另补非空 description**。本地将 price 存为 quoted_price。拒单需 reason，价格为空或 0。文件、子任务、依赖均保留原序。复用服务时，新方案应分配新的子任务 ID。 |
| 04 | 在 `core/wiring.py` 的 `get_file_binding(session)` 接入 `FileBinding.bind_inputs(task_id, owner_id, file_ids)`，复用任务事务完成归属校验和绑定，失败抛出业务异常。生产和集成测试均使用 04 的 `InputBinding`，覆盖并发绑定冲突、绑定后失败回滚及同键重试。文件授权、进度订阅和回查进程见 [04 平台集成联调](../docs/04-平台集成联调.md)。03 提供 GET tasks/{task_id}/subtasks，04 负责文件、成果和时间线。 |
| 02 | 受理返回 HTTP 202 和原业务 ID。订单查询的 status 可为本地 CONFIRMING 或 INVALID，其余沿用共享 OrderStatus。validation_status 表示托管交易状态。待核验时 escrow_amount 为 0。仅在托管有效后启动付费任务。 |
| 04、05 | 在 `backend/app/core/wiring.py` 注入 `services.catalog.Registry` 与 `services.orders.Availability`。登记与调价按用户配置网关凭证，确认时复核服务状态、能力和报价。注册后初始 OFFLINE，等待服务方报告可用状态。 |
| 01、04 | `get_results().apply(VerifiedResult(...))` 仅供内部已核验的 ESCROW、SETTLE、REFUND 使用。核对订单、任务、摘要、金额和交易号。有效结果、积分副本及事件同事务落库。事件写入方都先锁任务再分配 seq，事务提交且首次转换后再通知。分账和验收退款可复用 SubmitVote，执行失败退款可复用 RecordFailure。 |

上表的工厂均在 `backend.app.core.wiring`。04 提供服务适配器，由 01 串联业务流程。生产应用没有模拟回调路由，也没有人工退款入口。待组长确认本地待核验字段、有序文件引用、规划执行要求和投票交易复用约定。

## 执行服务对接

03 维护 [ExecutionService](app/services/executions.py) 和 [执行仓储](app/repositories/executions.py)。04 保留外部调用、文件授权、事件鉴权、推送和回查。通过 `backend.app.core.wiring.get_executions()` 获取服务。下列方法仅供后端调用，前端仍用现有执行详情、日志和 WebSocket 接口。

| 方法 | 约定 |
| --- | --- |
| `register_execution(order_id, *, review_id=None, subtask_ids=None, reason=None)` | 仅在托管交易有效且订单状态匹配时登记。首轮按订单、重做按订单和轮次去重。返回 `execution_id`、`status`、`dispatch`。仅 `dispatch=True` 时提供 `snapshot`，04 在提交后调用调度服务。重做快照提供首轮执行编号。 |
| `acknowledge_execution(execution_id)` | 调度受理或原编号回查确认后，原子更新根执行和任务。返回原编号与当前状态，重复确认不重启。 |
| `apply_event(event, key)` | 接收现有事件对象和原幂等键，返回 `event_id`、`seq`。仅仍在运行的子执行启动事件返回已授权的 `input_files`。事务提交后由 04 签发文件凭证，凭证不进日志和幂等回执。 |
| `recover_terminal(task_id, execution_id, payload)` | 仅处理已核验的子执行终态。与主动上报复用同一状态转换，返回日志回执。状态已推进时返回 `None`。失败必须匹配当前执行的有效 `RecordFailure` 交易。 |
| `append_log(task_id, event_type, payload, *, execution_id=None, event_id=None, at=None)` | 单独写入内部日志并返回 `event_id`、`seq`。若已有业务事务并已锁定任务，调用当前工作单元的 `u.executions.append_log(...)`，避免另开事务。 |

- 相同事件 ID 和相同内容重放返回原序号。幂等键或事件 ID 相同但内容不同返回 409。事务异常时状态、日志和幂等回执一起回滚，使用原编号和原键重试。
- 根执行登记时将原派发请求保存到 `metrics.dispatch_request`，不向执行详情接口返回该字段。响应丢失时保持 `PENDING`，先按原编号查询调度器；明确 404 时使用保存的原参数、原编号和原幂等键补发，查询超时仍等待。修复前的首轮待派发记录可从锁定方案恢复，旧第二轮记录缺少原请求时需核对原参数。回查未确认不能算作失败。
- 已由回查确认的完成或失败事件，迟到补报返回已有终态日志序号。失败补报还须匹配同一执行的 VALID 失败交易，不新增终态日志或重复计数。
- 事件仍需独立服务凭证。资源不存在、越权、状态冲突、参数不合法和数据库不可用分别按 404、403、409、422、503 处理。
- 在独立 PostgreSQL 测试库执行 `python -m pytest -q tests/backend/test_executions.py tests/backend/test_idempotency_keys.py tests/backend/test_bridge.py`，覆盖并发登记、重复事件、回滚重试、回执丢失、重做范围及幂等键兼容。

## 重启与故障处理

1. 规划结果与当前版本不符时拒绝写入。仅 DRAFT、QUOTED 可编辑。无托管与未决交易的 PLANNING 任务也可取消，迟到结果不能恢复已取消任务。
2. 01 用 `get_results().pending(after=..., limit=...)` 扫描未决订单，逐个调用 `claim(order_id)`。只有 DISPATCH 可让 04 首次提交 snapshot，保留原 actor_id、key 和 request_id。认领提交后才调用外部服务。
3. 返回 LOOKUP 时，先按 tx_id 查交易，否则按订单和任务查。若恰在认领后、发送前中断，保守地保持待核验，需 04 核实发送记录。超时、UNKNOWN 和查无结果均不能自动重发或解锁。同键重放只恢复受理回执，当前状态看订单查询。
4. 仅在托管 INVALID 且确认没有有效订单时，传 `no_valid_order=True` 释放该次名额，保留失败尝试并重新规划。退款原因仅限 EXECUTION_FAILED 与 REVIEW_REJECTED。结算与退款互斥，保留原价。
5. 数据库事务失败会回滚，可按业务 ID 回查后再应用同一核验结果。不要用清库或改余额修复未决交易。真实上传、AI 规划、签名、资金变化与跨组验收仍需联合验证。
