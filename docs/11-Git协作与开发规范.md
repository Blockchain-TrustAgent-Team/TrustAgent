# 11 Git 协作与开发规范

团队共用一个 GitHub 组织公开仓库，唯一长期分支为 `main`。组员从最新主线创建短期功能分支，推送到同一仓库，直接向 `main` 提交 Pull Request（PR）。无需个人副本或中间集成分支。

`main` 同时承担日常集成与最终交付。演示前在这条分支完成回归验证，记录已验证的提交，便于定位最终交付版本。

## 主分支保护与检查

所有成员（含组长）从功能分支发起 PR。组长在 Files changed 核对改动、验证记录和讨论后执行合并。组长自己的 PR 同样走该流程，可自行检查后合并。其他成员可以评论或协助复核，无需提交批准票。

|GitHub 经典保护规则（匹配 main）|配置目标|
|---|---|
|Require a pull request before merging|开启|
|Require approvals|关闭|
|Require conversation resolution before merging|开启|
|Do not allow bypassing the above settings|开启，包含管理员|
|Restrict who can push to matching branches|开启，仅组长，其他组员为 Write|
|Allow force pushes / Allow deletions|均关闭|

以上为团队约定。组长在 GitHub 核对实际生效的规则、其他管理员和例外权限。以普通组员发起的 PR 检查其无法合并，组长解决讨论后可合并。用组长自己的 PR 确认无需其他人批准。GitHub 的 PR 审核与平台内订单的三方验收相互独立。

## 功能分支

|编号|分支建议|负责范围|
|---|---|---|
|01|feature/core|shared、docs、backend/app/workflows|
|02|feature/frontend|frontend|
|03|feature/backend-base|database、backend/app/models、用户和任务 API|
|04|feature/backend-integration|backend/app/integrations、执行事件、文件与验收 API|
|05|feature/fabric|blockchain/network、blockchain/gateway、deploy|
|06|feature/evidence|chaincode 中 agent、order、evidence 与共享模型|
|07|feature/settlement|chaincode 中 wallet、review、settlement|
|08|feature/orchestrator|ai/orchestrator、ai/shared|
|09|feature/org2|ai/org2_agents|
|10|feature/org3-review|ai/org3_agents、ai/reviewer|

链码目录均在 blockchain/ 下。03 管理后端主入口和迁移，06 管理链码入口，08 管理公共 AI 客户端。共享文件先与负责人协调。接口调整在同一变更中更新文档、样例、调用方和测试。

## 日常协作

1. 先检查工作区并妥善保存未提交改动，从最新 `main` 创建分支。每个 PR 聚焦一个可验证的问题。
2. 提交标题使用 feat、fix、test、docs、refactor 或 chore，加模块名和明确动作。示例为 `fix(review): 拒绝上一轮成果的投票`。
3. 合并说明列明需求编号、改动路径、接口影响、运行方法、测试结果、未测项与恢复方式。跨组变更由调用方和提供方一起核对。
4. 按可独立验证的功能拆分 PR，供联调使用的变更在对应阶段验收前合入。合并前跑本模块检查与相邻接口示例。禁止覆盖他人分支、提交私钥、密钥、证书私钥目录、真实附件、数据库卷或模型缓存。
5. 进入完善阶段后冻结新增功能，优先合并影响主流程、实验复现或演示稳定性的修复。交付前从干净环境验证启动步骤，保留最后一个已验证版本。

## 示例：09 号成员

以下命令由成员在自己的本地仓库根目录分步执行。首次克隆后从这里开始。

```powershell
git status
git switch main
git pull --ff-only origin main
git switch -c feature/org2
```

完成修改后检查暂存内容，只提交自己负责的文件。

```powershell
git add -- ai/org2_agents
git diff --cached
git commit -m "feat(org2): 添加销售数据清洗"
git push -u origin feature/org2
```

在 GitHub 选择 base 为 `main`，compare 为 `feature/org2`，填写 [PR 模板](../.github/pull_request_template.md)。涉及接口时可邀请对接人复核。在原分支处理反馈并解决讨论。组长合并后同步主线，下次从新主线创建新的功能分支，例如 `feature/org2-statistics`。
