# Org3 图表、经营建议与中文报告

10 号维护本目录和 [Org4 独立评审](../reviewer/README.md)。执行器只接收文件 ID，原表、清洗和统计由 Org2 负责。评审与成果生成分别启动，使用各自的网关令牌和本地存储。

## 从真实分析文件生成报告

从仓库根目录运行。使用已安装根目录 `requirements.txt` 的 Python 环境。Windows 优先使用微软雅黑，也可以设置 `REPORT_FONT_PATH` 指向有中文覆盖的 TrueType 字体。两端应使用同一字体文件和依赖版本。Linux 可使用文泉驿正黑。

```powershell
python -m ai.org2_agents.demo
python -m ai.org3_agents.demo --source csv
python -m ai.org3_agents.demo --source xlsx
python -m ai.reviewer.demo --source csv --scope chart
```

- 输入为 09 生成的 `runtime/org2-demo/<来源>/analysis.json` 与 `changes.json`。CSV 与 XLSX 应得到有效 4 行、排除 1 行、销售额 450.00 元。
- 输出位于 `runtime/org3-demo/<来源>/charts/`。打开 `charts.png` 或 `report.pdf`。本地演示按所选范围复算，不创建订单、不签名。
- 加 `--insight` 会实际调用配置的模型，输出至同级的 `full/`，含 `insight.md` 和带建议的 PDF。只向模型提供需求和有限的汇总依据，不上传原始销售表。请只用许可演示的数据。

## 启动与配置

```powershell
python dev.py org3-agents
```

访问 [接口文档](http://127.0.0.1:8103/docs)。`GET /health` 仅表示服务在线。生产联调时为 Org3 和 Org4 分别提供环境，凭证分开挂载。请勿将令牌写入仓库或请求日志。

|配置|用途|
|---|---|
|`ORG3_SERVICE_TOKEN`|08 调度器查询目录、接单、执行及查询使用的 Bearer 凭证|
|`ORG3_AGENTS_TOKEN`|04 后端查询 Org3 状态的只读凭证，同时用于向后端查询本组织已确认的登记目录，双方配置须一致|
|`ORG3_GATEWAY_TOKEN`|05 分配的 Org3 服务签名身份，仅用于网关调用|
|`BACKEND_URL`、`BLOCKCHAIN_GATEWAY_URL`|沿用根配置，默认本机 8000 和 3000 端口，地址中不带 `/api/v1`|
|`ORG3_STORAGE_DIR`|默认 `storage/org3`，持久化执行状态、上传前原件及版本关系。每个目录只运行一个进程|
|`REPORT_FONT_PATH`|选填，指定图表与报告共同使用的本机字体文件|
|`LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY`|08 的 `shared.llm.JsonModel` 所需配置。缺少配置或封装时 InsightAI 显示 OFFLINE|

正式服务启动时及每 5 秒自动读取平台已确认的登记信息。三个固定服务标识分别为 `org3-chart`（`visualization`）、`org3-insight`（`insight`）、`org3-report`（`report`）。按服务标识加载真实编号、名称和当前报价，无需填写三个 `ORG3_*_AGENT_ID`，旧值不再读取。服务先启动、后注册时也会自动接入，重启后重新获取同一份目录。后端暂时不可达时业务接口返回 503，恢复后自动继续；模型和字体仍需分别满足可用条件。网关签名凭证仍单独配置。

如本地尚未合入 08 的 `shared/llm.py`，联调时可以在已核对分支来源后把该文件单独放在忽略目录，临时添加到当前终端的模块搜索路径。合入后正常启动即可。

```powershell
New-Item -ItemType Directory -Force runtime/role10-peer | Out-Null
git archive --output=runtime/role10-peer/model.tar origin/feat/08-ai-orchestrator shared/llm.py
tar -xf runtime/role10-peer/model.tar -C runtime/role10-peer
$env:PYTHONPATH = (Resolve-Path runtime/role10-peer).Path
python -m ai.org3_agents.demo --source csv --insight
```

## 接口与数据约定

沿用 [05 接口规范](../../docs/05-API接口与通信规范.md)。业务接口前缀为 `/api/v1`。写请求使用 `Idempotency-Key` 和带长度的 JSON，最大 512 KiB。

|接口|行为|
|---|---|
|`GET /agents`、`GET /agents/{agent_id}`|分页目录和详情，提供 capabilities、supported_inputs、price、status|
|`POST /agents/{agent_id}/evaluate`|按能力、JSON 输入和可用状态判断，拒单为 0 积分，成功时 reason 为空字符串|
|`POST /agents/{agent_id}/execute`|按子执行请求受理并返回 202。平台分配的 ID、轮次和尝试次数保持原值|
|`GET /executions/{execution_id}`|查询进度、metrics、outputs、确认失败交易号及待核验原因。仅展示已有效存证的交付|

|智能体|能力|报价|子执行所需的授权文件|交付|
|---|---|---:|---|---|
|ChartBot|visualization|150|analysis|chart，组合 PNG|
|InsightAI|insight|200|analysis|insight，UTF-8 Markdown|
|ReportGPT|report|250|analysis、所有已选 chart / insight，购入清洗时另需 change_log|report，中文 PDF|

- `input_files` 是文件 ID 数组。04 在 AGENT_STARTED 后发放的子执行 `file_token` 随执行请求交给服务，以 Bearer 方式下载和上传。接口不会从请求体读取签名身份。若另行配置了 `ORG3_BACKEND_TOKEN`，只在未传文件授权时使用，04 依然校验授权范围。
- 文件下载同时核对归属和摘要。元数据有成果编号时再查版本存证。没有 kind 时按内容识别已授权文件。图表和洞察绑定同一分析文件摘要。图表展示最近十二个有记录月份、地区销售额和商品销量前五，长标签会缩短。PDF 提供数据范围、排除数量、金额与限制说明。
- 经营建议按固定指标引用事实，金额由整数分格式化。模型只写行动建议。对明确不合规的建议最多请求一次修正。超时、授权不足、未确认的交易均保持待核验。次数与模型返回的用量见 metrics，未提供的 Token 数不估算。
- 受理前核验方案摘要、已购分工、余额、轮次和托管交易。文件数量不对返回 422，不占用执行编号。各智能体独立限制并发，图表和洞察可并行。首轮失败必须有有效失败交易才能换子执行编号重试。第二轮只执行链上允许的重做项，沿用原 artifact_id、增加版本。
- 上传中断后重放原请求会复用持久化的相同文件及上传键。网关提交结果未知时只查交易号或业务键，不能换键重发。状态查询和后台任务会回查已提交交易。若进程停在记录提交意图与实际发送之间，可能持续待核验，需要网关确认原请求。令牌不持久化，补发过期授权时用原请求和原幂等键。

## 跨组联调

以 04、05、06、07 已合入的 `b23835d` 和 08 的 `590f5c0` 为核对基线。以下是已定位的接入差异，暂未修改其他成员的模块。

1. 04 的规划请求带 `file_token`，08 的 PlanRequest 尚未声明该字段。08 还需将 AGENT_STARTED 回执的子执行令牌转交组织执行服务。
2. 04 和 08 需为购买清洗的报告任务授权并传递 `change_log`。当前调度只挑选分析、图表及建议，报告无法推断真实排除数量。
3. 09 目录缺少 08 筛选的 `supported_inputs`，接单成功时返回的空值也与 08 所需的字符串不同。09 下载前置成果还依赖 04 文件详情暂未提供的成果版本等字段。
4. 05 的验收查询需要提供本轮 votes，供 04 归档和 Org4 在交易号未知时回查。05 提交回执的业务编号按订单或验收编号返回，04 在交易详情中还会校验出现的成果或执行编号，真实网关联调需对照两类响应。

验证记录见 [Org4 说明](../reviewer/README.md#验证记录)。
