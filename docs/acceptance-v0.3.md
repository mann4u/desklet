"""v0.3 验收记录（本地历史与双服务隔离）。"""

# v0.3 验收记录

**运行环境**：macOS 15（Darwin 27.4.0，arm64），Python 3.12.15，PySide6 6.12.1，SQLite（Python 标准库 `sqlite3`），`QT_QPA_PLATFORM=offscreen`，模拟服务为本地 HTTP SSE。

| 用例 | 状态 | 观察结果 | 证据 |
|---|---|---|---|
| T04 | 通过（自动化） | A 完成后再发 B：B 请求的 messages 不含 A 内容与 A 回答，A 回答完整；B 使用 service-b 与独立凭据 | `tests/acceptance/test_v03_acceptance.py::test_t04_completed_a_then_b_does_not_leak_a_content` |
| T06 | 通过（自动化） | 切到 B 并重启后恢复 A 追问：请求发往 service-a 原地址与原凭据，messages 不含 B 草稿文本 | `tests/acceptance/test_v03_acceptance.py::test_t06_switch_to_b_restart_restore_a_and_follow_up` |
| T11 | 通过（自动化） | 跨月后删除最近一段对话并重启：未删除旧记录仍在，快捷恢复打开最近保留的对话 | `tests/acceptance/test_v03_acceptance.py::test_t11_cross_month_and_delete_recent_then_restart` |
| T12 | 通过（自动化） | 删除最后一段对话并重启：显示空白草稿，messages 与 attempts 均为 0，服务配置仍可用 | `tests/acceptance/test_v03_acceptance.py::test_t12_delete_last_conversation_then_restart_blank_draft` |
| T13 | 通过（自动化） | 生成中取消删除：请求继续；停止后确认删除成功；删除后迟到片段不能恢复对话 | `tests/acceptance/test_v03_acceptance.py::test_t13_cancel_delete_keeps_generating_then_stop_and_delete` |

**双服务隔离**：移除 A 的凭据后，A 的发送被拒绝且 B 收到额外请求数为 0（`test_dual_service_isolation_with_missing_a_credential`）。

**存储与迁移**：schema v1 建表与版本校验、拒绝高于程序版本的数据库（保留原文件）、升级前备份并 `PRAGMA integrity_check` 校验、损坏备份报错（`tests/unit/test_storage.py`）。

**服务配置**：自定义地址/模型/凭据索引；改变 base_url 生成新配置并禁用旧配置，换密钥不改标识；连接测试只发固定短句 `ping`（`test_service_registry_changes_address_creates_new_config`、`test_connection_test_sends_fixed_prompt_only`）。

**手动删除**：整段删除对话、消息与生成尝试在同一个事务内；失败回滚并提示；服务配置与密钥保留；恢复入口刷新到仍存在的最近对话（`test_delete_conversation_transaction_and_recovery_entry`、`test_delete_refuses_while_generating_then_succeeds_after_stop`）。

**待实机验证**：Windows 应用数据目录（`%APPDATA%/Desklet`）下的数据库读写与升级备份。
