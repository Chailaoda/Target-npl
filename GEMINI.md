# GEMINI.md

本仓库的全部开发、审查与合并规则在 `AGENTS.md`，这里不重复。开始任何任务前先完整阅读并遵守 `AGENTS.md`。

Antigravity / Gemini 补充说明：

- 分支前缀使用 `agy/`，例如 `agy/14-split-router`。
- 每个任务在独立工作树中进行：`git worktree add ../Target-npl-wt/<issue号> -b agy/<issue号>-<描述> origin/main`。
- 提交 PR 前完成 `AGENTS.md` 第 7 节的全部自检，并在 PR 中贴出实际结果。
