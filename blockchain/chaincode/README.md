# 06 注册、订单锁价与成果存证

此目录仍是 06/07 共用的一套 TypeScript 链码。06 提供注册与调价、订单校验与锁价、成果版本存证、摘要核验、失败记录、恢复查询及共享基础设施。

共享合约提供 `StartReview`、`SubmitVote`、`GetReview`。07 通过 `new TrustAgentContract(finance, reviews)` 注入资金和验收实现。默认端口在需要执行业务时返回 `DEPENDENCY_UNAVAILABLE`。已提交验收可按 `review_id` 查询，已成功的写请求可按原回执恢复。[Issue #9 接口约定](https://github.com/Blockchain-TrustAgent-Team/TrustAgent/issues/9#issuecomment-7837814222)

## 构建与测试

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

接入 07 后再验证：真实 900 积分冻结、第二次失败全额退款，以及 07 负责的验收、300/600 分账和第二轮拒绝退款。接入 05 后取得真实交易号、`VALID` 状态及区块号，再由 04 更新业务副本。当前不宣称完成这些联合验收。
