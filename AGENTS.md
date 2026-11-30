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
| **项目负责人（人）** | 确认需求方向；对第 10.2 节列出的**关键事项拍板**；裁决无法收敛的分歧 | — |
| **调度员**（默认 Claude Code） | 分析需求、拆分任务、创建 Issue、分派开发、**自动发起独立审查**、跟进修复、按第 10 节合并、汇总状态 | 违反第 10 节合并门槛；替负责人做方向决定 |
| **开发者** | 在独立工作树/分支中实现一个 Issue、完成自检、提交 PR、按审查意见修复 | 修改 Issue 范围以外的内容；自己批准自己 |
| **审查者** | 基于实际代码、测试和 Issue 验收标准独立审查，给出结论 | 只看 PR 描述下结论；直接改开发者分支（除非负责人指定） |

## 2. 标准流程

```
需求 → Issue（含验收标准）→ 工作树 + 分支 → 开发 → 本地自检 → PR → CI 全绿
     → 调度员发起独立审查 → 开发者修复 → 复审 → 按第 10 节合并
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
- **启用本地钩子**：每个新克隆或新工作树，在首个提交前必须先执行 `git config core.hooksPath .githooks`。
- **同步主干**：已推送到远端的分支用 `git fetch origin && git merge origin/main` 同步主干，不要 rebase，也不要强推；只有尚未推送的本地分支可以使用 `git rebase origin/main`。同步后需重新自检。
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

1. 严禁提交私有路径和敏感文件（详见 `docs/DISTRIBUTION.md`）：`.workbuddy/`、`.private-archive/`、`config/`、`profiles/`、`data/`、`output/`、`cache/`、`tmp/`、`vendor/`、`.venv/`、`control-web/node_modules/`、`control-web/dist/`、`.hygiene-private.json`、`.env*`（`.env.example` 除外）、密钥/证书、Cookie、数据库、日志、`project_dump*`、`review_package*`。
2. 不在源码、配置、测试、文档里写入真实账号、个人筛选方向、真实采集内容或本机绝对路径（含盘符路径与用户主目录路径）；确属说明性文字须按 `scripts/check_repo_hygiene.py` 规则加 `hygiene: allow` 标记。测试数据只用中性虚构样例（如“示例活动”）。
3. 不读取、打印、转存或提交任何密钥与 `.hygiene-private.json` 的内容；模型密钥由 Windows Credential Manager 管理（代码通过 `content_screening/credentials.py` 读取），离线测试不依赖模型或 GitHub 密钥。
4. 不执行真实在线采集、登录、模型付费调用，除非 Issue 明确要求且负责人已确认。
5. 不改写已推送的公共历史；不对他人的分支强推。
6. 不跳过、删除、注释掉测试来让 CI 变绿；不关闭卫生门禁。
7. 严格遵守第 10 节的合并门槛，不合并不满足条件的 PR；任何情况下不发布、不部署到生产，除非负责人明确要求。

> 说明：`.claude/settings.json` 中的权限拦截只是辅助防护，`main` 分支的真正保护依靠 GitHub 分支保护规则（配置见 `docs/开发流程.md`）。

## 6. 项目约束与架构原则

### 6.1 仓库定位与目录分层

- 本仓库是**脱敏公开源码分发版**：只包含通用源码、脱敏测试与中性示例，不包含真实筛选方向、个人模板、任务记录、密钥、登录态或真实采集内容。
- 后端 `content_screening/` 为 **Python 3.12+ 纯标准库**实现（`pyproject.toml` 的 `dependencies = []`），不引入第三方运行时依赖。新增任何运行时依赖、前端依赖或外部服务，都必须先在 Issue 中获得负责人同意。
- 遵守现有分层：
  - `content_screening/interests/scoring.py`：纯评分函数，不读写数据库。
  - SQL 只放在 repository 层；兴趣相关 SQL 集中在 `content_screening/interests/repository.py`。
  - `content_screening/interests/service.py`、`conflicts.py`、`profiles.py`：用例编排、冲突裁决与账号读模型。
  - `content_screening/http_api/`：声明式路由表（`router.py`）、领域处理器与常驻预览子进程。
  - `content_screening/control_server.py`：回环 HTTP 外壳（`127.0.0.1:8766`、`Host`/`Origin` 校验、CSRF `X-Control-Token`、请求体积限制与日志脱敏）。
- 前端为 `control-web/`（React + Vite + TypeScript + Tailwind），构建产物 `control-web/dist/` 不入库。

### 6.2 架构与设计原则（降熵）

- **单一事实源**：同一件事只在一个地方实现、一个地方配置。新增功能前先搜索是否已有实现，优先复用和收敛，不新建平行版本。
- **失败要显式**：返回明确错误码，不静默降级、不吞异常。
- **严控变更范围**：不做 Issue 没要求的“顺手优化”和过度设计；发现的其他问题记成新 Issue。
- **架构决策留档**：重大架构决策写入 `docs/architecture/`（ADR 格式：背景 / 决定 / 理由 / 后果）。

### 6.3 换行规范

- 换行符以 `.gitattributes` 为准：普通文本统一 LF，`*.bat`、`*.cmd`、`*.ps1`、`*.vbs` 为 CRLF。

### 6.4 MediaCrawler 与安全边界

- 所有 MediaCrawler 路径必须经由 `content_screening/vendor_env.py` 解析，禁止硬编码路径；上游基线与受控 fork 分目录存放且互不覆盖。
- 后端离线单元测试不得依赖 `vendor/MediaCrawler-controlled` 存在。
- 控制端只监听 `127.0.0.1`，执行 `Host`/`Origin` 校验、CSRF `X-Control-Token`、请求体积限制与日志脱敏（不记录查询串、请求头或密钥）。
- 内容分析仅依据公开正文证据，不推断敏感个人属性，不自动互动或联系账号。

## 7. 本地自检（提交 PR 前完成；本文件是自检命令的唯一权威清单）

```bash
python -X utf8 scripts/init_local.py
python -X utf8 scripts/check_repo_hygiene.py
python -X utf8 -m unittest discover -s tests
node --test tests/test_douyin_dom.cjs
npm --prefix control-web ci
npm --prefix control-web test
npm --prefix control-web run lint
npm --prefix control-web run build
uvx ruff@0.16.9 check content_screening scripts tests
python -X utf8 -m content_screening.control_server --preflight
```

- **发布清单规则**：发布载荷以 `content_screening/runtime_context.py` 中 `_iter_release_files` 的定义为准，包括：`content_screening/`、`schemas/`、`third_party/`、白名单 `scripts/`（不是整个 `scripts/` 目录）、`THIRD_PARTY_NOTICES.md`，以及根目录启动脚本（`launch.vbs`、`启动工作台.bat`、`打开规则控制端.cmd`、`配置方舟密钥.cmd`、`运行筛选任务.cmd`）。此外，`pyproject.toml` 参与实例绑定。只要改动了发布载荷文件或 `pyproject.toml`，提交前必须执行 `python -X utf8 scripts/build_release.py` 重建 `integration_manifest.json` 并一起提交，再运行 `--preflight` 复核。只要改动不涉及发布载荷文件和 `pyproject.toml`，就无需重建清单（注意：`THIRD_PARTY_NOTICES.md` 虽是根目录文档，但属于发布载荷，改了必须重建），不过运行 `--preflight` 仍要求先构建出 `control-web/dist/index.html`。
- 修 bug 先写能复现的测试，再修复。
- 在 PR 描述中贴出**实际运行**的命令与结果摘要，不得声称通过未运行的项。
- 只有在**本地环境确实无法运行**（如云端容器装不了依赖）时，某项可以写“未运行 + 原因”，且必须有 CI 中对应的 job 兜底并通过；CI 不覆盖的项不得以“未运行”提交。
- 与本 PR 无关的项（如未改发布载荷时的清单重建）写“不涉及”。
- 用 `git diff origin/main --stat` 确认变更范围与 Issue 一致，没有夹带无关文件。

## 8. Pull Request 规范

- 按 `.github/pull_request_template.md` 填写；标题同提交格式；正文写 `Closes #<issue号>`。
- 可先开 Draft PR；自检完成且满足第 7 节要求后再转为 Ready for review。
- CI（`.github/workflows/hygiene.yml`）必须全绿。CI 失败由开发者修，不得要求审查者“先看看”。

## 9. 审查规范

审查者必须**亲自读代码、核对 Issue 验收标准、看 CI 结果**，不能只看 PR 描述。

审查重点（按顺序）：
1. 是否完成 Issue 的每一条验收标准；是否越界修改。
2. 逻辑正确性、边界条件、错误处理、并发（SQLite WAL、后台进程）。
3. 是否违反第 5 节红线（隐私、路径、密钥）。
4. 是否违反第 6 节项目约束与架构原则（重复实现、新依赖、跨层、安全边界）。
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
审查结论：通过 / 需修改 / 阻断（审查者：<名称>，HEAD：<完整 SHA>）
```

> 说明：本仓库所有智能体共用同一个 GitHub 账号，GitHub 不允许 PR 作者批准自己的 PR，因此审查一律以**评论**形式提交（不使用 Approve / Request changes）。合并时只认针对**当前 HEAD** 的审查结论；具体合并门槛见第 10 节。

开发者处理审查意见：逐条回复“已修复（提交 SHA）/ 不同意（理由）”，修复后在 PR 评论 `请复审`。审查者复审只看新增变更与未关闭的意见，并针对新的 HEAD 重新发表带固定首行的结论。

### 9.1 审查的发起（由调度员负责，负责人无需手动安排）

PR 转为 Ready 且 CI 全绿后，调度员自动安排至少一个**与开发者不同会话**的独立审查者，按第 9 节固定首行格式发表审查结论，按可用性依次选用：

1. 独立审查会话：调度员新开一个不共享上下文的智能体会话，只给它 PR 编号与本文件，由它在 PR 发表固定首行格式的审查结论；
2. 负责人电脑上的 Codex / Antigravity（电脑已连接时），同样按固定首行格式发表结论。

如果以上两个独立审查入口都不可用，PR 保持待审，不以云端审查代替。

**Codex 云端审查（仅作补充）**：仓库开启 Codex 自动审查后由它自动触发，不再手动评论 `@codex review`（未开启自动审查时可评论 `@codex review`，两者不重复使用）。它不输出固定首行格式，仅作补充，不能单独构成“通过”。

**结论的认定**：只有按固定首行格式、且针对当前 HEAD 给出的结论计入第 10.1 节的共同门槛。对于 Codex 云端审查提出的意见，按第 9 节问题分级标准判定：属于 P0/P1 级的问题与其他审查者的 P0/P1 同等对待，只能按第 10.1 节关闭（修复并经复审确认，或经负责人裁决关闭），开发者单方面回复理由不算关闭；其余意见按 P2 对待。

审查者之间结论冲突、或开发者与审查者对 P0/P1 意见有分歧且两轮内无法收敛时，交负责人裁决（见第 10 节）。

## 10. 合并

本节是合并门槛的**唯一权威定义**。

### 10.1 共同门槛（所有 PR 必须同时满足）

- 当前 HEAD 上 CI 全绿（`scan`、`tests`），且无合并冲突；
- 当前 HEAD 上至少有一个独立审查者按第 9 节固定首行给出“通过”结论，且没有任何审查者针对当前 HEAD 的最新结论为“需修改”或“阻断”（已被负责人裁决覆盖的否决除外，见下文“分歧裁决”）；
- 所有 P0/P1 意见已修复并经复审确认（或经负责人裁决关闭），所有对话已解决。

**合并权限划分**：
- **普通 PR**（不涉及第 10.2 节任何关键事项）：满足共同门槛后，由调度员直接 Squash 合并，事后向负责人汇报（负责人通过本文件给予的常设授权）。
- **第 10.2 节关键事项 PR**：满足共同门槛后，调度员向负责人请求拍板；负责人针对**当前 HEAD SHA** 明确同意后，由调度员合并。负责人拍板不能代替 CI 和独立审查；若拍板后分支有新提交导致 HEAD 变化，需重新满足共同门槛并重新请求负责人拍板。
- **分歧裁决**：审查者之间结论冲突、或开发者与审查者对 P0/P1 意见分歧无法收敛时，交负责人裁决；裁决结论写入 PR 评论。负责人裁决只关闭裁决中点名的意见；被裁决的审查者需在同一 HEAD 上更新结论（或由调度员在 PR 评论中引用该裁决、注明该否决已被负责人裁决覆盖），之后重新核对共同门槛。若该 PR 涉及第 10.2 节关键事项，合并拍板仍须针对当前 HEAD 单独取得。

### 10.2 关键事项（必须负责人拍板后才能合并）

- 需求方向、优先级变化，或**有意**改变用户可见的既有交互、输出格式（修复缺陷、恢复 Issue 中写明的预期行为不算）；
- 新增或升级运行时依赖、前端依赖、外部服务；
- 修改数据库 schema、数据迁移、删除数据；
- 涉及真实在线采集、登录、付费模型调用、凭据处理；
- 修改本文件（`AGENTS.md`）、CI 工作流、分支保护或卫生门禁规则；
- 删除或大规模重写模块（单 PR 删除超过 300 行生产代码）；
- 审查者之间或开发者与审查者之间无法收敛的分歧。

调度员向负责人请求拍板时，用三五句话说清：改了什么、为什么、风险、审查结论、当前 HEAD SHA、建议（合并 / 不合并）。

### 10.3 合并操作

- 只用 **Squash merge**，合并提交标题沿用 PR 标题，且必须锁定已通过审查（及拍板）的 HEAD 提交：
  ```bash
  gh pr merge <号> --squash --match-head-commit <SHA>
  ```
- 合并后删除分支和工作树；确认关联 Issue 已关闭；在对话中向负责人汇报已合并的 PR。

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
- 合并一个 PR 后，其他进行中的分支按第 3 节方式同步主干（已推送的分支执行 `git fetch origin && git merge origin/main`，不 rebase、不强推；仅未推送的本地分支可 rebase）后重新自检。
