---
name: archive
description: 存档：每次决策执行完成后调用——登记开发决策日志 + 提交 Git 快照并推送，形成回退点，支持问题检索与工程化控制。
---

# 存档（archive）

每次「决策执行完成」后调用本 skill 存档，步骤：

1. 更新 `docs/开发决策日志.md`：登记本次决策要点（日期/模块/决策点/选项/决策/理由），同步模块索引。
2. `git status` 检查，确认 `.env` 未被跟踪（API Key 严禁提交）。
3. `git add -A` 后提交，commit message 格式：
   ```
   [模块] 决策摘要

   - 改动文件：...
   - 决策要点：...
   - 验证结果：测试 N 通过
   ```
   结尾附 `Co-Authored-By: Claude Code <noreply@anthropic.com>`。
4. `git push` 到远程仓库（远程未配置时提醒用户先完成 GitHub 凭证配置，本地提交照常进行）。
5. 输出存档摘要：commit hash + 决策日志索引条目位置，便于回溯。

存档即回退点：出现问题用 `git log --oneline` 定位决策对应提交，`git revert <hash>` 回退；决策日志按模块索引检索。
