# v1.0 验收记录（发布候选与功能冻结）

**运行环境**：macOS 15（Darwin 27.4.0，arm64），Python 3.12.15，PySide6 6.12.1，openai 3.74.1，SQLite（标准库），`QT_QPA_PLATFORM=offscreen`，模拟服务为本地 HTTP SSE。

| 用例 | 状态 | 观察结果 | 证据 |
|---|---|---|---|
| T01 | 通过（自动化） | 快捷键冲突：返回未注册与原因，托盘入口可用，设置可改键 | `tests/unit/test_windows_ops.py::test_null_backend_reports_conflict_reason`、`test_settings_dialog_shows_hotkey_warning_and_values` |
| T02 | 通过（自动化） | 预览剪贴板后取消：请求数与历史新增数均为零 | `tests/acceptance/test_v01_acceptance.py::test_t02_preview_clipboard_then_cancel_sends_nothing` |
| T03 | 通过（自动化） | A 生成时隐藏，打开 B 连续发送：活动请求峰值 1，B 草稿仍在 | `tests/acceptance/test_v01_acceptance.py::test_t03_hide_a_open_b_repeated_send_peak_one` |
| T04 | 通过（自动化） | A 完成后发 B：B 请求不含 A 内容，A 回答完整 | `tests/acceptance/test_v03_acceptance.py::test_t04_completed_a_then_b_does_not_leak_a_content` |
| T05 | 通过（自动化） | 停止 A 后注入延迟片段：A 保持已停止，B 内容不变 | `tests/acceptance/test_v04_acceptance.py::test_t05_stop_a_then_late_fragment_does_not_touch_b` |
| T06 | 通过（自动化） | 切到 B、重启、恢复 A：追问仍由 A 接收，未携带新剪贴板 | `tests/acceptance/test_v03_acceptance.py::test_t06_switch_to_b_restart_restore_a_and_follow_up` |
| T07 | 通过（自动化） | 原服务不可用/密钥失效：可读历史，未自动切换目标地址 | `tests/acceptance/test_v04_acceptance.py::test_t07_service_unavailable_keeps_history_and_no_redirect` |
| T08 | 通过（自动化） | 断流后重试或生成中强制退出：原片段标记中断，重试不重复问题 | `tests/acceptance/test_v04_acceptance.py::test_t08_stream_break_marks_interrupted_and_retry_does_not_duplicate`、`test_t08_forced_exit_during_generation_recovers_interrupted` |
| T09 | 通过（自动化） | 数据库不可写或迁移失败：明确提示，无静默丢失或覆盖 | `tests/acceptance/test_v04_acceptance.py::test_t09_database_unwritable_reports_and_keeps_data`、`test_t09_migration_failure_preserves_original_file` |
| T10 | 通过（自动化，非实机） | 升级前备份可校验，回退后数据可读；损坏备份被拒绝 | `tests/acceptance/test_v10_t10.py::test_t10_install_upgrade_rollback_with_verified_backup`、`test_t10_invalid_backup_rejected` |
| T11 | 通过（自动化） | 跨月后删除最近对话并重启：旧记录仍在，快捷恢复打开最近保留对话 | `tests/acceptance/test_v03_acceptance.py::test_t11_cross_month_and_delete_recent_then_restart` |
| T12 | 通过（自动化） | 删除最后一段对话并重启：空白草稿，无残留，服务配置可用 | `tests/acceptance/test_v03_acceptance.py::test_t12_delete_last_conversation_then_restart_blank_draft` |
| T13 | 通过（自动化） | 取消删除时继续生成；停止并确认删除后迟到片段不能恢复对话 | `tests/acceptance/test_v03_acceptance.py::test_t13_cancel_delete_keeps_generating_then_stop_and_delete` |

**全量自动化测试**：102 个通过（`pytest -q`），`ruff check` 无告警；版本号 1.0.0。

**公开审视与维护补充（2025-08 至 2025-09）**：修复了发送后立即停止的状态残留、上下文混入中断回答、界面草稿串写、重试重复用户消息、生成中对话重开丢状态、后台线程生命周期与界面跨线程访问、服务地址变更后的默认服务同步等问题；新增真实 HTTP 模拟服务的应用级流程测试（`tests/integration/test_app_flow.py`）与打包配置校验测试。

**发布包内容核对（自动化部分）**：`.gitignore` 排除 `.venv/`、`*.db`、`*.log` 与本地缓存；`tests/`、`docs/` 与历史数据库不进入 Windows 打包配置（`packaging/desklet.spec` 只收 `src/desklet/app.py`）。

**待 Windows 实机验证**：在无 Python/Qt 的干净 Windows 电脑上安装、升级、回退；托盘图标、`RegisterHotKey` 实际注册、焦点恢复、Windows 凭据管理器读写；记录实际测试的 Windows 版本与处理器架构。操作步骤见 `docs/release-checklist.md`。
