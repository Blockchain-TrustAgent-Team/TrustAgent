# 06 本地验证记录

日期：2026-12-18。基线：`e367045`。本地分支：`feat/06-registration-evidence`。本次仅修改 `blockchain/chaincode/`，未提交、推送或创建远程 PR；GitHub 仓库未修改。

环境：Windows PowerShell，Node.js 24.15.0，npm 11.12.1，Python 3.12.7。依赖按既有 package-lock.json 安装，未升级 Fabric 或修改锁文件。

## 已实际执行

以下 npm 命令在 `blockchain/chaincode/` 下运行。git diff --check 在仓库根目录运行。

| 命令 | 实际结果 |
|---|---|
| `npm.cmd ci --ignore-scripts` | 成功安装既有锁文件依赖；沙箱首次安装因缓存写入受限失败，经授权重新执行成功 |
| `npm.cmd run build` | TypeScript 生产构建通过，生成 dist/index.js |
| `npm.cmd test` | **51 项通过，0 失败、0 跳过**，含 06 原有 37 项、验收对接 8 项、07 原始金额测试 6 项 |
| `node node_modules/fabric-shim/cli.js metadata generate --file dist/metadata.json` | 官方 CLI 成功加载编译后的合约并生成元数据；不是部署或链上交易 |
| `git diff --check` | 通过 |

Fabric CLI 从生产入口生成的元数据包含 7 个 SUBMIT 和 10 个 EVALUATE。新增的 StartReview、SubmitVote 均为写交易，GetReview 为只读查询。两套端口的真实四组织链路待 05、07 联调。

## 测试覆盖

| 文件 | 数量 | 主要覆盖 |
|---|---:|---|
| tests/orders.test.ts | 11 | 默认资金依赖拒绝、完整注册请求摘要、越权、金额边界、锁价、三种幂等路径、任务恢复、DAG、托管失败、确认与调价并发 |
| tests/evidence.test.ts | 9 | 六种必交成果、原件/修改摘要比对、版本不可覆盖、归属、清单完整性、按购买项验收、重做闭包、混合版本、终态写保护 |
| tests/failures.test.ts | 9 | 失败去重、新执行编号、排除未决/超时、部分交付、退款端口异常回滚、同交易多动作、历史分页、竞争提交、第二轮失败 |
| tests/common.test.ts | 8 | Python/TypeScript 摘要一致、既有文档摘要、非法 JSON、session 写集语义、事件聚合、公开元数据、重启回查、标识/自报身份限制 |
| tests/review.test.ts | 8 | 公开方法委托、同键与换键恢复、按身份去重、索引与订单授权、依赖缺失、回滚、并发和多动作事件 |
| tests/amounts.test.cjs | 6 | 07 原始金额测试，覆盖 900 和 700 两种方案、多订单冻结、退款及资金边界 |

07 兼容基线为 `6711a7bd9bef6d191c319aee2b8c451c0c4dbbcc`。联合测试直接运行该提交的金额源码和 CJS 测试；验收端口用例将其分账函数返回的无原型字典写入 Review、事件及回执。测试账本中的投票处理器用于验证委托行为，真实授权票数及钱包变动由 07 联调验证。

跨语言测试实际导入现有 `backend.app.domain.common.digest`，验证中文、emoji、JSON 转义、数字形式字段名、安全整数和数组顺序。另校验仓库 order.json、review.json 已有摘要，未修改样例或后端算法。

## 证据边界与待联调项

- Harness 是测试账本，模拟已提交状态、待写集和键版本冲突；它不是 Peer、Ordering Service 或完整 Fabric MVCC 实现，不验证真实背书、证书或网络恢复。
- recordingFinance 仅在 tests/ 中记录调用并填写 Order 后置条件，不实现钱包、积分守恒、分账或真实退款。生产默认 FinancePort 抛 DEPENDENCY_UNAVAILABLE，绝不自动使用替身。
- 第二轮测试直接构造“07 已完成首轮拒绝”的测试账本快照；未实现或宣称通过真实投票。
- `test-tx-*` 为测试框架编号，不能作为链上交易证据。文档既有样例的交易号和文件摘要占位值仅用于字段/摘要兼容测试。
- 未运行四组织网络，未取得真实 VALID/INVALID、区块号或钱包余额；未执行 900 冻结、300/600 分账及两条真实退款的联合验收。
- 未修改或运行 05 网关、03/04 后端、数据库、AI 和前端的业务集成测试。未部署已有业务账本，没有执行数据迁移。

## 后续验收责任

1. 05：配置证书属性、真实部署及提交结果查询；验证网关解码、错误映射与回执恢复。
2. 07：实现 FinancePort；接入清单辅助函数、Review 快照和轮次字段；验证真实余额、分账、退款与投票。
3. 04：计算真实文件字节摘要，补齐核验 order_id，接入请求回执及链上有效性后更新数据库副本。
4. 06：上述依赖接通后复测权限、并发、重放、混合版本清单和失败原子性，追加真实交易证据，保留本次模拟记录的标识。

接口与字段以 [INTEGRATION.md](INTEGRATION.md) 为本次 06 实现说明；如团队后续调整共同协议，应同步实现、向量和文档后复测。
