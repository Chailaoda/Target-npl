# 规则 Web 控制端

本地回环控制端：编辑任务目标与筛选规则、启动采集分析、观察实时结果、人工复核。默认地址 `http://127.0.0.1:8766`，端口由 `deployment.json` 声明。

## 能力范围

- **任务目标**：自然语言目标经模型编译为 `task/policy/collection` 统一任务包，落草稿后再保存。
- **处理规则**：名称、标识、主题表达式、歧义回复与本地分类规则。
- **证据门槛**：态度、意向、推广、身份的原句门槛，以及接受条件与排序分。
- **采集设置**：关键词、页数、作品与评论上限、间隔、请求额度与时限；采集渠道固定直连，不提供代理切换。
- **导入 / 导出 / 完整 JSON**：导入先载入为草稿，不直接覆盖生效配置。
- **规则预览**：只跑本地规则，不触发采集或模型调用；在带四秒时限的独立子进程中执行，复杂正则不会阻塞服务。
- **版本历史**：完整快照不可覆盖，可重新载入为草稿再应用。
- **实时监控**：左侧实际采集的作品/评论，右侧通过证据门槛的候选内容，约每 2 秒增量读取。
- **复核与冲突**：模型判不准的内容进入复核队列，归属冲突单独成栏。

## 保存与流水线连接

保存时把规则与采集配置写入同一快照 `data/control/versions/<revision>/`，并原子更新 `config/control-active.json` 指针。旧版本保留，`profiles/*.json` 与 `config/collection.json` 不被覆盖。

`workflow run`、`workflow collect-run` 与直接运行采集脚本的默认配置都读取这套活动快照；显式参数仍可选择特定文件。运行中的任务继续使用启动时选定的快照，下一批读取新版本，避免中途规则漂移。

字段、枚举、正则与数值范围由后端校验，无效导入不能成为活动版本。跨窗口保存以 ETag 检查，跨进程以文件锁串行提交。

## 安全边界

- 仅监听 `127.0.0.1`；校验 `Host` 与 `Origin`，防 DNS Rebinding 与跨站提交。
- 写操作要求 `X-Control-Token` 会话令牌，使用 `secrets.compare_digest` 比较。
- 不暴露 API 密钥；不接受任意路径读写，报告路由限定在该任务输出目录内。
- HTML 报告单独下发 sandbox CSP，抓取来的公开文本无法在本机页面执行脚本。
- 服务日志只记录方法与路径，不记录查询串或请求头。

## 启动与验证

```powershell
python -X utf8 scripts/init_local.py
python -X utf8 scripts/start_control.py --open
python -X utf8 -m unittest discover -s tests
npm --prefix control-web test
npm --prefix control-web run build
python -X utf8 scripts/build_release.py
```

首次运行前必须先构建前端并生成发布清单，否则 `--preflight` 会以 `FRONTEND_BUILD_MISSING` 失败并给出要执行的命令（`control-web/dist` 属构建产物，不入库）。`scripts/init_local.py` 也会在结尾提示这三步。
