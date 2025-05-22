"""v0.4 验收记录（后台单任务与故障恢复）。"""

# v0.4 验收记录

**运行环境**：macOS 15（Darwin 27.4.0，arm64），Python 3.12.15，SQLite（标准库），`QT_QPA_PLATFORM=offscreen`，模拟服务为本地 HTTP SSE。

| 用例 | 状态 | 观察结果 | 证据 |
|---|---|---|---|
| T05 | 通过（自动化） | 停止 A 后注入延迟片段：A 保持已停止且文本不变，B 无消息、草稿保留，请求数 1 | `tests/acceptance/test_v04_acceptance.py::test_t05_stop_a_then_late_fragment_does_not_touch_b` |
| T07 | 通过（自动化） | 原服务不可用/密钥失效：可读历史，未切换目标地址，未发出请求；改默认服务不影响已绑定对话 | `tests/acceptance/test_v04_acceptance.py::test_t07_service_unavailable_keeps_history_and_no_redirect` |
| T08 | 通过（自动化） | 断流后重试：原片段标记中断，重试不重复问题；生成中强制退出：重启后已收片段保留并标记中断 | `test_t08_stream_break_marks_interrupted_and_retry_does_not_duplicate`、`test_t08_forced_exit_during_generation_recovers_interrupted` |
| T09 | 通过（自动化） | 数据库不可写：明确提示、草稿保留、无请求发出；迁移失败（版本过高）：原文件保留不被空库覆盖 | `test_t09_database_unwritable_reports_and_keeps_data`、`test_t09_migration_failure_preserves_original_file` |

**补充核对**：
- 空闲超时：等待增量超过阈值转为 `TIMEOUT` 中断并可手动重试（`tests/unit/test_storage.py::test_idle_timeout_interrupts_stalled_stream`）。
- 停止与自然完成竞态：只接受一次终态（`test_stop_and_finish_race_accepts_only_one_terminal_state`）。
- 保存失败：最终事件 `save_failed=True`，界面显示未保存并提供复制入口（`test_save_failure_marks_final_message_unsaved`）。
- 诊断日志：只记录事件、匿名请求编号、耗时与错误类别，不含问题/回答/剪贴板/密钥（`test_diagnostics_logs_no_user_content`）。

**v0.4 通过条件核对**：T01–T09 与 T11–T13 均有自动化用例覆盖（T01 见 v0.2 记录，T10 属 v1.0 实机）；任意时刻最多一个活动生成请求（`tests/unit/test_core.py::test_only_one_active_request`、`tests/integration/test_streaming.py::test_repeated_send_clicks_produce_single_request`）；新草稿不自动发送、错误服务不收到请求、恢复旧对话不重复生成（`test_t07_*`、`test_t08_*`）。
