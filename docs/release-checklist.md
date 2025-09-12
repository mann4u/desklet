# 发布清单（v1.0）

## 依赖与版本

- [ ] `requirements.lock` 固定全部直接与传递依赖版本。
- [ ] 复核 `docs/dependencies-and-licenses.md` 的许可证与来源（含 `httpx2` 等传递依赖）。
- [ ] 记录构建环境：Windows 版本、Python 版本、PySide6 版本、打包工具版本。

## 打包

- [ ] 在 Windows 上执行 `pyside6-deploy -c packaging/desklet.spec` 生成目录式 Windows 包并压缩。
- [ ] 在无 Python 或 Qt 的干净 Windows 电脑上启动测试包。
- [ ] 检查发布包中不含：个人历史（`desklet.db`）、测试密钥、开发日志（`diagnostics.log`）、`.venv`、测试夹具。

## 验收（T01–T13）

- [ ] T01 快捷键被占用时启动：托盘可打开设置，换键后能唤起。
- [ ] T02 预览剪贴板后取消：请求数和历史新增数均为零。
- [ ] T03 A 生成时隐藏，打开 B 连续发送：活动请求峰值 1，B 草稿仍在。
- [ ] T04 A 完成后发出 B：B 请求不含 A 内容，A 回答完整。
- [ ] T05 停止 A 后注入延迟片段：A 保持已停止，B 内容没有变化。
- [ ] T06 切到 B、重启、恢复 A：追问仍由 A 接收，未携带新剪贴板。
- [ ] T07 原服务不可用或密钥失效：可读历史，未自动切换目标地址。
- [ ] T08 断流后重试，或生成中强制退出：原片段标记中断，重试不重复问题。
- [ ] T09 数据库不可写或迁移失败：有明确提示，无静默丢失或覆盖。
- [ ] T10 在干净机器上安装、升级和回退：能启动，符合版本的备份可恢复。
- [ ] T11 跨月启动，删除最近一段对话后重启：未删除的旧记录仍在，快捷恢复打开最近保留的对话。
- [ ] T12 删除最后一段对话，重启并快捷恢复：显示空白草稿，无残留，服务配置仍可用。
- [ ] T13 对正在生成的对话取消删除，再停止并确认删除：取消时继续生成，删除成功后迟到片段不能恢复对话。
- [ ] 记录实际测试的 Windows 版本与处理器架构。

## 自动化

- [x] `pytest -q` 全量通过（89 个用例）。
- [x] `ruff check src tests` 无告警。
- [x] CI 配置覆盖 Linux 与 Windows（`.github/workflows/ci.yml`）。

## 文档

- [ ] 首次配置（`docs/first-run-setup.md`）。
- [ ] 演示脚本（`docs/demo-script.md`）。
- [ ] 排障与故障恢复（`docs/troubleshooting.md`）。
- [ ] 已知限制（`docs/known-limitations.md`）。
- [ ] 验收记录（`docs/acceptance-v*.md`）。
