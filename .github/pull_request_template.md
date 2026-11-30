<!-- 规范见 AGENTS.md 第 8、9 节。标题格式：<类型>(<范围>): <中文描述> (#issue号) -->

## 关联 Issue

Closes #

## 实际变更

<!-- 改了什么、为什么这样改。列出主要文件。 -->

## 自检结果（AGENTS.md 第 7 节）

<!-- 贴实际运行结果；规则见 AGENTS.md 第 7 节：本地确实无法运行的写“未运行 + 原因”且须由 CI 兜底，不得勾选未运行的项 -->

- [ ] 卫生门禁 `check_repo_hygiene.py`
- [ ] 后端测试 `unittest discover -s tests`
- [ ] DOM 测试 `node --test tests/test_douyin_dom.cjs`
- [ ] 前端 `npm test` / `lint` / `build`
- [ ] `ruff check`
- [ ] `--preflight`（改了发布载荷时已重建 `integration_manifest.json`）
- [ ] 变更范围与 Issue 一致，无无关文件

## 风险与影响

<!-- 可能影响的功能、数据、性能；是否涉及数据库 schema、依赖、外部服务 -->

## 回滚方式

<!-- 通常为 revert 本 PR 的 squash 提交；涉及数据迁移时写明额外步骤 -->

## 开发者

<!-- 智能体名称，例如 Claude Code / Codex / Antigravity -->
