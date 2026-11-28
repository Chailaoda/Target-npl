# AGENTS.md — 多智能体协同开发规范（权威来源）

本文件是本仓库**唯一**的开发、审查、合并规范。Claude Code、Codex、Antigravity/Gemini 及今后接入的任何智能体都必须遵守。
`CLAUDE.md`、`GEMINI.md` 只负责把各自的智能体引到这里，**不得另写一套规则**；规则有变化只改本文件。

相关文档各管一件事，不互相复制：

| 文档 | 管什么 |
| --- | --- |
| `AGENTS.md`（本文件） | 智能体怎么开发、自检、提交、审查、交接 |
| `README.md` | 使用者怎么安装、运行、离线验证 |
| `docs/DISTRIBUTION.md` | 哪些内容永远不能入库、历史清洗步骤 |
| `docs/开发流程.md` | 项目负责人（人）日常怎么指挥这套流程、需要手动配置什么 |

---

## 1. 角色

角色按**任务**分配，不按模型固定。同一个智能体可以这次开发、下次审查，但**同一个 PR 的开发者和审查者不能是同一个会话**。

| 角色 | 职责 | 不得做 |
| --- | --- | --- |
| **项目负责人（人）** | 确认需求方向、决定任务分配、批准重大变更、**最终授权合并** | — |
| **调度员**（默认 Claude Code） | 分析需求、拆分任务、创建 Issue、分派、汇总状态、按授权执行合并 | 未获授权合并；替负责人做方向决定 |
| **开发者** | 在独立工作树/分支中实现一个 Issue、完成自检、提交 PR、按审查意见修复 | 修改 Issue 范围以外的内容；自己批准自己 |
| **审查者** | 基于实际代码、测试和 Issue 验收标准独立审查，给出结论 | 只看 PR 描述下结论；直接改开发者分支（除非负责人指定） |

## 2. 标准流程

```
需求 → Issue（含验收标准）→ 工作树 + 分支 → 开发 → 本地自检 → PR → CI 全绿
     → 独立审查 → 开发者修复 → 复审 → 负责人授权 → Squash 合并到 main
```

1. **没有 Issue 不开工**。负责人口头提的小改动，调度员先补一个 Issue 再分派。纯文档错字可例外，但仍走 PR。
2. 一个 Issue 只对应一个 PR；一个 PR 只解决一件事。大需求先拆成可独立验收的子 Issue。
3. Issue 中的“禁止修改”范围是硬约束。发现必须越界才能完成时，停下来在 Issue 里说明，等负责人决定。

## 3. 分支与工作树

- `main` 受保护：**任何智能体不得直接推送、强推或改写 `main` 的历史**。
- 分支命名：`<智能体>/<issue号>-<简短英文描述>`，如 `claude/12-dedup-scoring`、`codex/13-fix-preview-timeout`、`agy/14-split-router`。
  - 云端会话被平台指定了分支名时，用平台的分支名，并在 PR 描述里写明对应 Issue。
- **一个任务一个工作树**。不允许两个智能体同时在同一目录里改文件。
  - Codex：新建会话时选 Worktree。
  - Claude Code / Antigravity：`git worktree add ../Target-npl-wt/<issue号> -b <分支名> origin/main`。
- 开工前先 `git fetch origin` 并以最新的 `origin/main` 为基础；不得把其他任务的未提交修改带进来。
- 运行态隔离：`config/`、`profiles/`、`data/` 在每个工作树里各自独立（`deployment.json` 的 `state_root` 是 `.`），新工作树先跑一次 `python -X utf8 scripts/init_local.py`。
  控制端默认端口 `8766`，**同一时间只允许一个工作树启动控制端服务**；单元测试不需要启动服务。
- 合并或放弃后删除工作树与分支：`git worktree remove <路径>`。

## 4. 提交规范

- 格式沿用仓库现有风格：`<类型>(<范围>): <中文描述> (#<issue号>)`
  - 类型：`feat` 新功能 / `fix` 修复 / `refactor` 重构（行为不变）/ `test` / `docs` / `chore` / `ci`
  - 示例：`fix(preview): 预览进程超时后释放句柄 (#13)`
- 一次提交只做一件事；不要把格式化、重命名和逻辑修改混在一起。
- 提交信息、代码注释、PR 内容中**不写**模型名称、本机绝对路径、个人信息。

## 5. 红线（任何情况下都不得违反）

1. 不提交 `docs/DISTRIBUTION.md` 列出的私有路径和内容：`config/`、`profiles/`、`data/`、`output/`、`.workbuddy/`、`.private-archive/`、`.hygiene-private.json`、数据库、日志、Cookie、密钥。
2. 不在代码、配置、测试、文档里写入真实账号、个人筛选方向、真实采集内容、本机绝对路径。测试数据只用中性虚构样例（如“示例活动”）。
3. 不读取、打印、转存任何密钥（方舟密钥在 Windows 凭据管理器里，代码通过 `content_screening/credentials.py` 读取）。
4. 不执行真实在线采集、登录、模型付费调用，除非 Issue 明确要求且负责人已确认。
5. 不改写已推送的公共历史；不对他人的分支强推。
6. 不跳过、删除、注释掉测试来让 CI 变绿；不关闭卫生门禁。
7. 未经负责人在当前对话或 PR 中明确授权，不合并 PR，不发布、不部署。

## 6. 架构原则（降熵）

- **单一事实源**：同一件事只在一个地方实现、一个地方配置。新增功能前先搜索是否已有实现，优先复用和收敛，不新建平行版本。
- **运行时只用 Python 标准库**（`pyproject.toml` 的 `dependencies = []`）。新增任何运行时依赖、前端依赖、外部服务都必须先在 Issue 中获得负责人同意。
- 遵守现有分层（见 `README.md`「工作台结构」）：
  - 评分逻辑是纯函数（`interests/scoring.py`），不读写数据库；
  - SQL 只放在 repository 层；
  - HTTP 路由走 `http_api/router.py` 声明式路由表；
  - MediaCrawler 路径只通过 `vendor_env.py` 解析，不硬编码。
- 失败要显式：返回明确错误码，不静默降级、不吞异常。
- 不做 Issue 没要求的“顺手优化”和过度设计；发现的其他问题记成新 Issue。
- 重大架构决策写入 `docs/architecture/`（ADR 格式：背景 / 决定 / 理由 / 后果）。

## 7. 本地自检（提交 PR 前必须全部通过）

```bash
python -X utf8 scripts/init_local.py
python -X utf8 scripts/check_repo_hygiene.py
python -X utf8 -m unittest discover -s tests
node --test tests/test_douyin_dom.cjs
npm --prefix control-web ci
npm --prefix control-web test
npm --prefix control-web run lint
npm --prefix control-web run build
uvx ruff check content_screening scripts tests
python -X utf8 -m content_screening.control_server --preflight
```

- **发布清单规则**：只要改动了发布载荷（`content_screening/`、`scripts/`、`schemas/`、`third_party/`、`THIRD_PARTY_NOTICES.md` 及根目录启动脚本），提交前必须执行 `python -X utf8 scripts/build_release.py` 重建 `integration_manifest.json` 并一起提交，否则 `--preflight` 会失败。只改文档、测试、`.github/` 不需要重建。
- 修 bug 先写能复现的测试，再修复。
- 在 PR 描述中贴出**实际运行**的命令与结果摘要；没有运行的项要写“未运行”及原因，不得声称通过。
- 用 `git diff origin/main --stat` 确认变更范围与 Issue 一致，没有夹带无关文件。

## 8. Pull Request 规范

- 按 `.github/pull_request_template.md` 填写；标题同提交格式；正文写 `Closes #<issue号>`。
- 可先开 Draft PR；自检全部通过后再转为 Ready for review。
- CI（`.github/workflows/hygiene.yml`）必须全绿。CI 失败由开发者修，不得要求审查者“先看看”。

## 9. 审查规范

审查者必须**亲自读代码、核对 Issue 验收标准、看 CI 结果**，不能只看 PR 描述。

审查重点（按顺序）：
1. 是否完成 Issue 的每一条验收标准；是否越界修改。
2. 逻辑正确性、边界条件、错误处理、并发（SQLite WAL、后台进程）。
3. 是否违反第 5 节红线（隐私、路径、密钥）。
4. 是否违反第 6 节架构原则（重复实现、新依赖、跨层）。
5. 测试是否真的覆盖了改动；有没有为了通过而弱化断言。

问题分级：

| 级别 | 含义 | 处理 |
| --- | --- | --- |
| **P0** | 数据泄露、数据损坏、红线违规 | 必须修复，阻断合并 |
| **P1** | 功能错误、回归、验收标准未满足 | 必须修复，阻断合并 |
| **P2** | 可维护性、命名、次要边界 | 建议修复，可记新 Issue |
| **Nit** | 风格偏好 | 不阻断 |

每条意见写清：位置（文件:行）、问题、触发场景、建议。审查结束发一条总结评论，第一行固定为：

```
审查结论：通过 / 需修改 / 阻断（审查者：<智能体名称>）
```

> 说明：本仓库所有智能体共用同一个 GitHub 账号，GitHub 不允许 PR 作者批准自己的 PR，因此审查一律以**评论**形式提交（不使用 Approve / Request changes），合并门槛由“CI 全绿 + 审查结论为通过 + 负责人授权”共同构成。

开发者处理审查意见：逐条回复“已修复（提交 SHA）/ 不同意（理由）”，修复后在 PR 评论 `请复审`。审查者复审只看新增变更与未关闭的意见。

## 10. 合并

- 合并条件（全部满足）：CI 全绿；最新审查结论为“通过”；所有对话已解决；负责人明确授权。
- 只用 **Squash merge**，合并提交标题沿用 PR 标题。
- 合并后删除分支和工作树；调度员在 Issue 中确认关闭。

## 11. 交接

任务中途换智能体，或会话即将结束时，在对应 Issue 评论里留交接记录：

```
## 交接
- 分支 / PR：
- 已完成：
- 未完成：
- 已知问题 / 风险：
- 下一步建议：
- 自检结果：
```

接手者先读 Issue、交接记录和 PR 全部评论，再继续。

## 12. 并行开发规则

- 调度员分派并行任务前，检查各 Issue 预计修改的文件；**预计改同一文件的任务不并行**，按依赖排序。
- Issue 之间的依赖写在 Issue 的“依赖”字段；被依赖的 PR 合并前，依赖方不开工或基于其分支开发并在 PR 中注明。
- 合并一个 PR 后，其他进行中的分支需要 `git fetch && git rebase origin/main`（自己的分支）后重新自检。
