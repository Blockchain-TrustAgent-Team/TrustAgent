# Org4 独立 AI 评审

参考评审免费。新 BUYER_V1 轮次中，10 号的服务仅按需提供参考意见，不提交资金票；旧 MULTI_V1 轮次保留原 AI 投票兼容。不提供监督员投票、结算或退款接口。Org4 从原表重新清洗和聚合，不读取 Org3 的本地数据库，不导入 Org2 的清洗与统计实现。

## 运行方式

使用 [Org3 启动说明](../org3_agents/README.md) 中同一组依赖和中文字体。在仓库根目录运行。

```powershell
python dev.py ai-reviewer
```

默认端口 8104。可通过 [接口文档](http://127.0.0.1:8104/docs) 查看字段。独立启动两个服务也可以使用 `python dev.py org3-agents ai-reviewer`。正式部署分别挂载凭证。

|配置|对应用途|
|---|---|
|`AI_REVIEWER_TOKEN`|04 调用 Org4 的 Bearer 令牌|
|`ORG4_GATEWAY_TOKEN`|05 为 AI_REVIEWER 签名实例配置的服务令牌，不能复用 Org3 或监督员身份|
|`BACKEND_URL`、`BLOCKCHAIN_GATEWAY_URL`|文件服务与网关基址|
|`ORG4_STORAGE_DIR`|默认 `storage/org4`，存储每轮评审状态、原文和投票回查信息。每个目录单进程|
|`REPORT_FONT_PATH`|与 Org3 保持一致。固定版式验证要求同版本模板、字体和渲染依赖|
|`LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY`|只在需要文字评价时调用 08 的共享模型封装，评审进程可单独配置|

### 不接链的功能演示

```powershell
python -m ai.org2_agents.demo
python -m ai.org3_agents.demo --source csv
python -m ai.reviewer.demo --scope clean
python -m ai.reviewer.demo --scope chart
```

- 换表时生成和评审都追加 `--source xlsx`。清洗范围检查表与变更记录。图表范围还检查统计文件和图表。
- 具备共享模型封装与配置后，`python -m ai.reviewer.demo --scope report` 可核验含图表的本地 PDF。用 `python -m ai.org3_agents.demo --insight` 生成完整成果后运行 `python -m ai.reviewer.demo --scope full`。
- 输出中的 `scope=LOCAL` 表示没有链上验收。文件名标识本地交付，摘要取当前文件。程序仍会用原表复算以发现内部错误。通过、反对、等待处理分别返回进程退出码 0、1、2。正式 HTTP 路径只使用订单绑定的实际编号及摘要。

## 从验收到投票

1. 04 在本轮存证和验收生效后发送 `POST /api/v1/reviews`。请求携带 `Idempotency-Key`，字段按 [文档 05](../../docs/05-API接口与通信规范.md#独立评审8104)。`input_files` 仅含一份 CSV 或 XLSX 的完整描述。另传 `file_ids` 对象，将清单每个 artifact_id 映射到本轮 file_id，以及 04 发放的 `file_token`。令牌不入库，刷新授权可原键重放。
2. 服务返回 202。核验需求摘要、清单摘要、订单快照、托管交易、当前轮次和原表摘要。按成果 ID 和版本向网关查实际存证，核对交易有效性、子任务及智能体。第二轮允许未变的前置成果继续使用 V1。
3. 按原始行号逐项复核清洗和隔离记录。按明细金额拆分整数分、独立聚合并排序。按复算结果复绘组合图核对像素，校验经营建议中实际引用的数字、分析版本及必要章节。PDF 先比较复算重制的完整文件，再提取页面文字核对金额、行数及范围。该方式针对本项目模板，重新排版、另存、字体或依赖差异可能导致拒绝，不适合任意第三方 PDF。
4. 独立模型读取用户交付要求、任务背景、实际成果与程序核验结果，逐条给出结论和依据。清洗表、变更记录、统计 JSON 以及可提取的建议、PDF 文字每份最多发送 16000 字符，并标明截断；图像参考程序核验结果。清洗表可能含销售明细，演示使用合成或获准发送的数据。保留模型配置、用量及逐条评语。
5. 固定 `ai_report`，按 [文档 04](../../docs/04-数据库及链上数据结构设计.md#共用摘要与核验) 的规范 JSON 计算 SHA-256，再通过 Org4 网关身份调用 `POST /api/v1/reviews/{review_id}/votes`。提交 round、artifact_manifest_hash、decision、score、report_hash，反对时尽可能标记 rejected_artifact_ids。请求体不能指定签名人。
6. 04 通过 `GET /api/v1/reviews/{review_id}` 读取 `data.ai_report` 原文。投票后追加的交易号不参与报告摘要。网关确认 VALID 才将评审作业标为 COMPLETED，实际结算与验收结果以链上为准。

## 逐条评审与异常

新首轮验收使用 BUYER_V1，买家可选请求参考意见。服务复用下列读取与复算，但只保存报告并返回 `reference_only=true`、COMPLETED，不提交 AI 票。买家未调用 AI 或 AI 不可用均不影响验收/结算，后台不自动派发新规则的 AI 请求。下文关于投票、报告链上摘要及归档的描述只适用于升级前的 MULTI_V1 轮次；第二轮继承首轮规则。

用户的 requirements 直接作为验收标准；为空时使用任务描述，不再生成额外模板。模型为每条要求返回索引、PASS / FAIL / UNKNOWN、理由和成果编号，服务检查索引完整且唯一、成果引用合法。报告的 requirement_reviews 保存原要求与对应评价，不使用固定五维评分。

total_score 是模型基于本次要求的整体评价，仅用于兼容已有投票接口。全部满足、程序无确定错误且分数至少80时同意；明确不满足且分数低于80时反对。证据不足、模型超时、非法引用、漏项或分数与结论冲突时保留 PENDING，不投票、不计执行失败。程序确定的错误不能被模型覆盖。旧报告不重算、不改写报告摘要。

暂时无法读取、原表不可信、交易未确认、超时或文字评价不可用时保留 PENDING。用相同参数和幂等键重新发起可恢复未完成评审。已提交的交易只按交易号或验收记录中的 AI 票回查，不能通过重开轮次或换键重复投票。

结构化格式错误单独处理：评审输出额度为 6000 token，每条解释要求简短。首次调用失败后最多纠正两次，仅反馈安全的字段路径和失败类型，不回传模型原文。区分输出截断、非法 JSON、字段缺失、枚举错误和长度/范围错误；不记录输入值、供应商响应正文或凭证。成功报告的 `model_config.model_calls` 记录本轮调用次数。连接异常、UNKNOWN 和业务结论冲突不作为格式纠正重试。

三次格式尝试均失败时，作业保留 PENDING，并持久保存 `format_retry_exhausted=true` 和 `pending_reason`；重复派发、轮询或重启不再调用模型，也不投票、不触发执行失败退款。买家在原验收页面查看原因，排查配置后点击“重试 AI 评审”，可解除暂停并获得一轮新的最多三次尝试。内部 `POST /api/v1/reviews/{review_id}/retry` 仅接受已认证平台服务，拒绝运行中、已生成报告、已提交或非格式暂停的作业。恢复后沿用原请求、原幂等键、原验收轮次并重新签发文件授权，不改动已有买家票。

## 验证记录

- 基线为 `b23835d`，08 分支为 `590f5c0`。Windows、Python 3.12.10，按仓库依赖运行。`python -m unittest discover -s tests/bridge` 通过 12 项，`python -m unittest discover -s ai/org2_agents/tests` 通过 27 项。
- 本地专用验证覆盖 19 项 Org3 接口、15 项 Org4 接口、16 项成果与评分检查，以及 102 组 CSV 和 XLSX 独立复算对照。验证脚本不随业务代码交付。修改 PDF 金额并更新文件摘要仍得到反对，临时读取失败、模型超时均不投票。并发重复请求、已提交交易重启回查和第二轮版本复用通过。
- 本机 HTTP 联调执行了 100、350、700、900 积分四种组合，使用 08 真实规划与调度、09 和 10 的执行服务以及 04 的授权和文件校验函数。临时适配 08/09 目录与报价字段、子执行令牌和变更记录传递。文件存储与网关使用隔离替身，详见 [交接差异](../org3_agents/README.md#跨组联调)。
- 另以合成表调用真实模型验证完整报告及评审，后端摘要计算一致。未验证真实 PostgreSQL 授权存储、四组织 Fabric 签名、真实交易、分账或退款。上述离线验证结果不计作正式链上实验。
