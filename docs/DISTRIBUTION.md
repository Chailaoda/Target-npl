# 源码发布边界

本仓库是**公开的脱敏源码分发版**，不是原私人工作目录的镜像，也不包含原目录的 Git 历史。

## 提交内容

通用 Python 引擎、MediaCrawler 适配器、React 控制端源码、CLI/MCP 接口、任务 schema、脱敏离线测试、新建中性配置示例、安装说明、第三方许可文件。

## 不提交内容

原有领域模板、个人目标与关键词、历史方案与现场记录、真实内容样本、采集结果、报告、数据库、模型调用回执、任务版本、浏览器状态、Cookie、凭据、API/GitHub Key、原始项目打包与全文转储、虚拟环境、npm 依赖与构建产物。

`.gitignore` 排除的本地路径（只留本机，永不入库）：

| 路径 | 内容 |
| --- | --- |
| `/.workbuddy/` | AI 工作日志、项目记忆 |
| `/.private-archive/` | 历史方案、现场核验、真实内容样本、个人任务示例、一次性清洗脚本 |
| `/.hygiene-private.json` | 本地私有关键词表（只给门禁读，见下） |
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

CI 中的同等检查见 `.github/workflows/hygiene.yml`。

门禁分两层，公开仓库里**不含任何个人词表**：

- **通用规则**（随代码发布）：禁止入库的路径与文件类型、任意本机绝对路径（`C:\...`、`/Users/...`、`/home/...` <!-- hygiene: allow -->），系统目录如 `C:\Program Files` 除外。
- **私有词表**（只在本机）：把个人目标词、账号名写进 `.hygiene-private.json`（已在 `.gitignore`）或用 `HYGIENE_PRIVATE_RULES` 指向外部文件，脚本启动时合并。文件缺失时只跑通用规则，这正是 CI 的行为。

把具体敏感词写进公开脚本，等于用一份“要隐藏的词表”反向公布它们；因此脚本只报告“命中本地私有术语”，不打印命中内容。

## 公开历史已泄露时的重写

仅用新提交删除文件**不会**抹除历史。需要清洗时按下列顺序执行（清洗脚本是本地一次性工具，放在 `.private-archive/scripts/`，**不随仓库分发**，因为它会列出被删除的文件名）：

1. 先用 `git bundle create` 完整备份所有引用。
2. `git filter-repo --invert-paths` 移除私有路径，`--replace-text` 用**正则**覆盖盘符路径的斜杠/反斜杠两种写法，`--mailmap` 统一提交邮箱，`--message-callback` 清理提交信息里的本机路径与工具署名。
3. 同步删除远端旧分支：`refs/pull/*` 是只读引用，强推删不掉，需要删除仓库重建或联系 GitHub Support 清理 PR 缓存。
4. 历史改写会改变所有 SHA。**最后**再重跑 `npm --prefix control-web run build` 与 `scripts/build_release.py`，并同步 `deployment.json` 的 `base_commit`，然后推送。

## 跨平台发布摘要

源码分发版必须能在任意操作系统的干净克隆上通过 `--preflight`。为此：

- `.gitattributes` 把文本文件锁定为 LF（Windows 启动脚本锁定 CRLF），消除 `core.autocrlf` 造成的字节差异；
- `release_payload()` 对文本再做一次 CRLF→LF 规范化哈希作为第二重保险；
- `control-web/dist/` 只校验入口存在，**不计入 `build_digest`**——vite 产物不保证跨平台比特级一致；
- `instance_binding` 只由 `deployment.json` 静态字段与 `pyproject.toml` 内容决定，不含本机路径。

`integration_manifest.json` 的 `integration_head` 记录的是**生成清单时的基线父提交**（无法自引用），`verify_release()` 不校验它；`base_commit` 参与实例绑定，必须是重写后的真实根提交。CI 在 ubuntu-latest 上同时验证「克隆构建后不重建清单直接预检」与「重建清单后预检」。

## MediaCrawler

上游代码使用官方仓库与固定版本复现，不复制进本仓库。原有私人工作目录不因发布而清空，运行状态与凭据保留在本机。

示例规则是重新编写的虚构测试配置（主题为「示例活动」等中性词），不是原有个人模板。
