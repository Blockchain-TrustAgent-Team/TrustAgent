# 11 Git 协作与开发规范

团队共用一个 GitHub 组织公开仓库，唯一长期分支为 `main`。组员从最新主线创建短期功能分支，推送到同一仓库，直接向 `main` 提交 Pull Request（PR）。无需个人副本或中间集成分支。

`main` 同时承担日常集成与最终交付。演示前在这条分支完成回归验证，记录已验证的提交，便于定位最终交付版本。

## 已有仓库的分支名称对齐

如果首次初始化使用了 `master`，由组长在开始团队开发前统一名称。先检查分支与工作区。只有当前分支为 `master` 且尚无本地 `main` 时，执行以下重命名和推送命令。

```powershell
git status
git branch -avv
git branch -m master main
git push -u origin main
```

随后在 GitHub 将默认分支设为 `main`，并按下文配置权限。远程旧分支在默认分支和成员使用情况核对完成后再清理。文档更新本身不会重命名实际分支。

## 首次配置（组长在 GitHub 上操作）

首次上传前逐项检查公开内容。主分支建立后，在成员开始推送前配置以下规则。这些是配置目标，仓库内的文档和 PR 模板不会自动启用保护。

- 组长管理仓库，组员拥有 Write 权限。默认分支选 `main`。
- 保护 `main`，要求 PR、至少一名有权限的其他成员批准、追加提交后撤销旧批准、合并前解决讨论。
- 将规则应用于管理员，限制更新主分支的人员为组长。禁用强制推送和删除。组长自己的 PR 同样由其他成员批准。
- 首次用小型文档 PR 确认审批前不能合并，并核对普通成员没有直接更新主分支的权限。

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
4. 每天至少准备一次可集成的小变更。合并前跑本模块检查与相邻接口示例。禁止覆盖他人分支、提交私钥、密钥、证书私钥目录、真实附件、数据库卷或模型缓存。
5. D8 后仅合并影响主流程、实验复现或演示稳定性的修复。D9 从干净环境验证启动步骤，保留最后一个已验证版本。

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

在 GitHub 选择 base 为 `main`，compare 为 `feature/org2`，填写 [PR 模板](../.github/pull_request_template.md)。邀请接口对接人审核。修改意见在原分支处理并重新申请审核。组长合并后同步主线，下次从新主线创建新的功能分支，例如 `feature/org2-statistics`。
