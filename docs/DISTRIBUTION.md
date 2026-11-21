# 源码发布边界

本仓库是**公开的脱敏源码分发版**，不是原私人工作目录的镜像，也不包含原目录的 Git 历史。

## 提交内容

通用 Python 引擎、MediaCrawler 适配器、React 控制端源码、CLI/MCP 接口、任务 schema、脱敏离线测试、新建中性配置示例、安装说明、第三方许可文件。

## 不提交内容

原有领域模板、个人目标与关键词、历史方案与现场记录、真实内容样本、采集结果、报告、数据库、模型调用回执、任务版本、浏览器状态、Cookie、凭据、API/GitHub Key、原始项目打包与全文转储、虚拟环境、npm 依赖与构建产物。

`.gitignore` 排除的本地目录（只留本机，永不入库）：

| 路径 | 内容 |
| --- | --- |
| `/.workbuddy/` | AI 工作日志、项目记忆 |
| `/.private-archive/` | 历史方案、现场核验、真实内容样本、个人任务示例 |
| `/config/`、`/profiles/` | 本机运行配置与个人筛选模板（由 `scripts/init_local.py` 从 `examples/` 生成） |
| `/data/`、`/output/`、`/cache/`、`/tmp/` | 运行态数据、报告、缓存 |
| `/vendor/` | 受控 MediaCrawler fork |

上述路径即使历史上被跟踪过，也不应再次加入索引；提交前确认 `git ls-files` 不含它们。

## 提交前门禁

```bash
python -X utf8 scripts/check_repo_hygiene.py           # 扫描索引中的越界路径与敏感词
python -X utf8 scripts/check_repo_hygiene.py --staged  # 只扫描暂存区（pre-commit 用法）
```

启用本地钩子（一次性）：

```bash
git config core.hooksPath .githooks
```

CI 中的同等检查见 `.github/workflows/hygiene.yml`。门禁覆盖三类规则：禁止入库的路径、本机绝对路径（`[REDACTED]\...`、`[REDACTED]\...` <!-- hygiene: allow -->）、个人目标与真实样本关键词。

## 公开历史已泄露时的重写

仅用新提交删除文件**不会**抹除历史。若历史中已推送过敏感内容：

```bash
bash scripts/purge_public_history.sh --dry-run   # 先看将重写哪些路径
bash scripts/purge_public_history.sh             # 备份 bundle 后重写并强推
```

脚本先 `git bundle create` 完整备份，再用 `git filter-repo` 移除指定路径，最后要求显式确认才强推。重写后所有协作者必须重新克隆。

## MediaCrawler

上游代码使用官方仓库与固定版本复现，不复制进本仓库。原有私人工作目录不因发布而清空，运行状态与凭据保留在本机。

示例规则是重新编写的虚构测试配置（主题为「示例活动」等中性词），不是原有个人模板。
