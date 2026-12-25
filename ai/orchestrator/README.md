# 08 规划与调度

08/09/10 已在本地独立分支集成并完成真实文件与接口测试；本次最新结果及跨组修复见 [联调记录](联调记录.md)。旧的待接通描述保留为初始交付背景。

本模块属于成员 08。默认使用可解释的销售任务规则规划，不需要模型密钥。生产代码只调用配置的真实组织服务、后端和网关；没有自动通过、固定交易号或模拟执行开关。测试替身全部在 `tests/orchestrator/`。

## 本机启动

在仓库根目录运行，已安装全项目依赖时可跳过安装：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r ai/orchestrator/requirements.txt
.\.venv\Scripts\python.exe -m ai.orchestrator.configure
.\.venv\Scripts\python.exe dev.py orchestrator
```

访问 <http://127.0.0.1:8001/docs>。`configure` 仅补缺失项，保留已有 `.env`，生成的服务令牌不输出。已有同名空配置需在本机填写。Swagger 的每次业务调用都须传 `Authorization: Bearer <ORCHESTRATOR_SERVICE_TOKEN>`，所有 POST 另传 `Idempotency-Key`。令牌从本机配置读取，不放截图、演示记录或 PR。

独立调度仅需上述四个 Python 包；不必先安装 pandas 或启动 PostgreSQL。只支持一个进程、一个 worker；本地 SQLite 保存在忽略提交的 `runtime/orchestrator/`，不要同时启动多个实例。健康检查只表示 HTTP 可用。

## 自测与演示

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-backend-test.txt
.\.venv\Scripts\python.exe -m pytest tests/orchestrator -q
.\.venv\Scripts\python.exe -m pytest tests/orchestrator/test_demo.py -s -q
```

自测演示显示 100、350、900 积分的不同方案、五项服务调度和并行性；另有 700 积分不含建议的测试。**测试中服务、文件引用、交易均为替身，不是正式项目演示，不会生成真实销售分析或 PDF，也不代表链上测试通过。** 正式演示必须接通下面的真实接口。

## 配置与调用边界

| 配置 | 用途 |
|---|---|
| `ORCHESTRATOR_PLANNER=rules` | 默认规则模式，仅支持销售分析；拒绝不能识别的需求 |
| `ORCHESTRATOR_SERVICE_TOKEN` | 后端调用调度接口使用的独立服务令牌 |
| `ORCHESTRATOR_STATE_PATH` | 调度自身的持久化路径，默认 `runtime/orchestrator/state.sqlite3` |
| `BACKEND_URL` / `BACKEND_SERVICE_TOKEN` | 后端地址及事件上报凭证 |
| `ORG2_AGENTS_URL` / `ORG2_SERVICE_TOKEN` | Org2 地址及能力查询、接单、执行凭证 |
| `ORG3_AGENTS_URL` / `ORG3_SERVICE_TOKEN` | Org3 地址及能力查询、接单、执行凭证 |
| `BLOCKCHAIN_GATEWAY_URL` / `GATEWAY_SERVICE_TOKEN` | 网关地址及只读查询凭证，不挂买家签名密钥 |

地址默认取根 `.env.example` 的本机端口，不含 `/api/v1`。HTTP 只允许本机回环地址，远程地址须 HTTPS。凭证缺失时业务调用返回 503，不降级为匿名。文件通过 `file_id` 传递，不读取调用方提供的本地路径。

需要模型时设 `ORCHESTRATOR_PLANNER=llm`，并填 `LLM_BASE_URL`（包含供应商要求的 `/v1`）、`LLM_MODEL`、`LLM_API_KEY`。`shared/llm.py` 提供 `JsonModel.generate(system, content, schema)`，返回通过 Pydantic 校验的对象及模型、参数、usage。模型不能指定报价、地址、工具或任意代码；失败明确报错，不伪装为规则成功。当前未验证真实供应商兼容性。

## 接口

以下路径均带 `/api/v1`，统一响应 `code/message/data/request_id`。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/plans` | 按文档 05 接收任务、方案编号和任务快照；202 异步受理 |
| GET | `/plans/{plan_id}` | 返回 QUOTED 或 DRAFT、拒单原因、子任务、总价、摘要 |
| POST | `/executions` | 第一轮根执行；先从网关核验有效托管和完整锁价快照 |
| GET | `/executions/{execution_id}` | 根执行、子执行、成果、实际返回的 metrics、待核验原因 |
| POST | `/executions/{execution_id}/retry` | 首次有效失败项重试一次；后台也会自动安排 |
| POST | `/executions/{execution_id}/revise` | 核验首轮链上拒绝，建立第二轮根执行，复用未变成果 |

`POST /executions` 在文档 05 的“锁定方案”位置使用 `plan` 对象，包含 `task_id、plan_id、task_revision、description、requirements、input_files、subtasks、plan_hash、total_amount`；`subtasks` 每项需有 `description` 和报价字段。外层再传 `execution_id、task_id、plan_id、order_id、round、escrow_tx_id、input_files`。字段均按 `models.py` 校验，不能直接传带 `planner_mode/metrics/status/items` 等附加字段的整个规划响应。

`plan_id/task_id/根 execution_id` 由调用方创建，调度原样保留。子任务 ID 由 `plan_id+capability` 稳定生成，规划崩溃恢复不更换已发出的子任务 ID。首次派发及重试使用不同的子 execution_id；同一次请求重发沿用幂等键。第二轮根 ID 由 revise 创建方（调度）生成并返回。

规则模式按用户明确提到的服务拆解，图表、洞察、报告自动补统计依赖；没有要求的建议、图表、报告不自动收费。清洗是否需要不能仅凭文件名确定：当前依照用户明确需求。每种能力固定服务接单，报价来自服务响应并与目录一致，不竞价、不按成功率排名。

任务可无附件提交规划，但当前销售服务需要且只支持一份 CSV/XLSX。缺少附件或格式不匹配时，规划返回空 DRAFT 和具体 reason，后端将任务退回草稿供用户补充，不创建付费订单。后端接受报价前还会核验实际销售表字段。LLM 对不支持的领域返回空 capabilities，展示暂不支持原因，不虚构通用执行能力。未来接入无文件服务时，应随该服务增加对应输入约束，再放开此处的销售表检查。

执行先登记 `AGENT_STARTED` 并等待后端确认，再派发。只读输入成果按 kind 筛选：分析读取清洗表，绘图和洞察读取 analysis，报告读取 analysis 和所选图表/洞察。完成只表示计算交付；调度不发布链上成功、结算或退款事件，不开启验收、不投票、不操作钱包。

## 恢复和重做

SQLite 保存根、子执行、幂等请求和事件发件箱。事件重发沿用 event_id。网络超时、文件响应缺项、非法响应均保留原执行编号并查询，不计失败。只有组织失败记录业务键匹配且交易 VALID，才允许 attempt=2；第二次失败后由合约退款。已查询到有效的执行失败退款时停止调度。

已查询确认受理、但仍为 PENDING/RUNNING 的子执行，可通过原执行接口、原业务参数和幂等键重入，传入 AGENT_STARTED 回执中新签发的短期文件授权。执行服务校验原请求指纹并复用既有检查点，不创建新作业或增加失败次数。查询结果未知时不据此重入，先继续回查。

派发意图写入后、HTTP 发出前崩溃时，先查询原执行。订单仍允许执行且组织端明确返回 404，才使用原子执行编号、原业务参数和原幂等键补发，并重新获取仍在运行的子执行文件授权。查询超时或未知状态继续等待，不增加 attempt 或确认失败。

订单已结算或退款时，先核对锁定快照、托管归零及终态交易 VALID，再只读查询未结束的子执行，复用原有成果和失败记录校验。已成功的子任务保留成功；验收拒绝退款不等于执行失败。历史根执行即使已标记失败，只要仍有未结束子记录，后台也继续核对。查询超时、404 或结果不匹配时保留待核验原因，不重新派发、重试、上报事件或再次操作积分。根执行的 COMPLETED 表示交付执行完成，不代替订单的验收与结算结果。

HTTP 适配层保留真实的 404、409、422 等状态，不从错误文字推断状态；网络异常、非法响应或服务端故障仍按 503 等待核验。回归测试包含真实本机 HTTP 请求，避免测试替身跳过状态转换后掩盖恢复缺陷。

重做按链上首轮票据标记的成果找到子任务及全部后继；没有标记时重做全部购买项。调用方不能缩小范围。09/10 应根据 `order_id/subtask_id/kind` 查自己保留的旧成果，在 round=2 上传时沿用原 artifact_id、增加 version；调度验证版本，不增加任何收费项。旧成果保留来源，不伪造重新执行记录。

## 交接及待验证

本次仅改 `ai/orchestrator/`、新增共享模型封装及 `tests/orchestrator/`，未修改 09/10、后端、网关、数据库迁移或公共接口文档。没有新增根依赖，独立依赖文件受根版本约束。以下内容应在 AI 组联调前由对应成员对齐：

| 对接人 | 具体事项 |
|---|---|
| 01/04 | 确认执行请求中锁定快照字段名 `plan`；把规划结果已知字段交给现有 Plans.save；实现服务令牌和文件授权；接收规划/执行事件并按 event_id 去重 |
| 09 | 实现 Org2 agents 分页目录、evaluate、execute、执行查询；返回真实 cleaned_table/change_log/analysis；按 round 保持成果版本 |
| 10 | 提供 Org3 三种能力及上述接口；图表/洞察读取同版分析，报告等待依赖；独立评审仍由后端调用 |
| 05/06/07 | 网关订单查询返回文档 04 完整锁定字段；失败按业务键查询需返回关联 tx_id；验收查询返回 status/round/votes；交易查询提供 tx_id 和 VALID 状态 |

正式联调还需真实文件授权、四组织 Fabric、真实失败及拒绝票据、生成真实中文 PDF。完整链上执行、清洗总额 45000 分、真实模型 Token 和耗时实验均未由本次测试证明。D8 动态协作实验须按文档 06 用真实模块另行运行，不得把自测时长或替身数据用于实验结论。
