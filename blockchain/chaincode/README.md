# 06 注册、订单锁价与成果存证

此目录仍是 06/07 共用的一套 TypeScript 链码。06 提供注册与调价、订单校验与锁价、成果版本存证、摘要核验、失败记录、恢复查询及共享基础设施。

共享合约提供 `StartReview`、`SubmitVote`、`GetReview`、`GetSettlement`、`GetWallet`。默认构造函数已接入 07 的资金和验收实现，也可通过 `new TrustAgentContract(finance, reviews)` 注入测试端口。`GetSettlement` 按 `order_id` 查询，仅允许订单读取权限内的身份。`GetWallet` 只允许买家查询本人钱包、Org2/Org3 身份查询本组织钱包；平台代查范围仍待 04/05/07 确认。受限的 `InitializeFinance` 仅允许 Org4 的 `INITIALIZER` 证书通过离线部署流程调用，不开放公共 HTTP。其交易名与参数仍待 05 核对。已成功的写请求可按原回执恢复。[Issue #9 接口约定](https://github.com/Blockchain-TrustAgent-Team/TrustAgent/issues/9#issuecomment-7837814222)

## 构建与测试

当前新验收使用 BUYER_V1：买家同意即在同一交易结算，首轮拒绝免费重做，第二轮拒绝进入争议，监督员裁决结算或退款。AI 不允许为新轮次投票。已开启的旧轮次（无规则字段或 MULTI_V1）保留原多方规则，第二轮继承首轮。已有本地链 2.0/2 切换时使用 [统一指南第 11 节](../../docs/本地部署与完整联调复现指南.md#11-更新代码与升级已有环境)，不要清空账本。

在仓库根目录运行（Windows 使用 `npm.cmd`）：

```powershell
npm.cmd --prefix blockchain/chaincode ci --ignore-scripts
npm.cmd --prefix blockchain/chaincode run build
npm.cmd --prefix blockchain/chaincode test
```

测试需要 Node.js 及 Python 3.10+。跨语言用例直接调用现有后端的 `digest`；默认运行 `python`，可通过 `TRUSTAGENT_TEST_PYTHON` 指定解释器绝对路径。可以临时设置 `CORE_CHAINCODE_LOGGING_LEVEL=error` 减少 Fabric 注解日志。

生产入口为 `dist/index.js`；测试单独编译到忽略的 `dist-tests/`。测试目录中的 `recordingFinance` 只记录接口调用及填写后置条件，不是资金算法，不能作为演示余额证据。`Harness` 区分已提交状态、交易写集和版本校验；测试通过不能替代真实 Fabric 的签名、背书和提交验证。

## 代码边界

| 目录 | 内容 |
|---|---|
| `contracts/` | 唯一公开入口 `TrustAgentContract`，只负责分派 |
| `models/` | Agent、Order、Evidence、Failure、清单快照、回执等共享模型 |
| `common/` | 身份、参数、规范 JSON、错误、每交易独立的 LedgerSession |
| `services/` | 06 业务与查询；manifest 提供给 07 的纯校验和重做范围计算 |
| `ports/` | 07 资金与验收业务的调用契约 |
| `logic/` | 07 提交 `6711a7b` 的金额计算函数，配套测试为 `tests/amounts.test.cjs` |
| `tests/` | 单元、模拟并发、摘要兼容与异常用例，包含明确标识的测试替身 |

完整调用参数、组织角色、07 接入要求与回查规则见 [INTEGRATION.md](INTEGRATION.md)。测试证据和待联调项见 [VALIDATION.md](VALIDATION.md)。

## 独立验收与联合验收

06 可独立验证：两组织服务登记与调价、价格和 DAG 校验、版本不可覆盖、原件/修改副本摘要比对、清单完整性、部分重做复用、失败去重、查询与历史、资金依赖缺失时无部分写入。

07 的本地账本测试已覆盖 900 积分冻结、第二次失败全额退款、验收、300/600 分账和第二轮拒绝退款。接入 05 后还需取得真实交易号、`VALID` 状态及区块号，再由 04 更新业务副本。当前尚未完成真实网络联合验收。
