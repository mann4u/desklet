# v0.2 验收记录（Windows 日常操作）

**运行环境**：macOS 15（Darwin 27.4.0，arm64），Python 3.12.15，PySide6 6.12.1，`QT_QPA_PLATFORM=offscreen`。Windows 实机测试机尚未接入，托盘/快捷键/焦点恢复的 Win32 路径为代码级实现，非实机验证。

| 用例 | 状态 | 观察结果 | 证据 |
|---|---|---|---|
| T01 | 通过（自动化，非实机） | 快捷键冲突时返回未注册与原因；托盘入口仍可打开设置并改键；窗口显示冲突提示 | `tests/unit/test_windows_ops.py::test_null_backend_reports_conflict_reason`、`test_settings_dialog_shows_hotkey_warning_and_values`、`test_floating_window_shows_hotkey_warning` |
| T02 | 通过（自动化） | 预览剪贴板后取消：请求数与历史新增数均为零 | `tests/acceptance/test_v01_acceptance.py::test_t02_preview_clipboard_then_cancel_sends_nothing` |
| T03 | 通过（自动化） | A 生成时隐藏，打开 B 连续发送：活动请求峰值 1，B 草稿仍在 | `tests/acceptance/test_v01_acceptance.py::test_t03_hide_a_open_b_repeated_send_peak_one` |

**v0.2 通过条件核对**：托盘菜单（唤起/恢复/设置/退出）与信号转发（`tests/unit/test_windows_ops.py::test_tray_actions_emit_signals`）；全局快捷键解析与冲突降级（`test_parse_hotkey_common_forms`、`test_parse_hotkey_rejects_invalid`、`test_null_backend_reports_conflict_reason`）；设置存储与损坏文件回退（`test_settings_store_round_trip_and_corrupt_file`、`test_settings_store_handles_bad_version`）；单实例锁（`test_single_instance_lock`）；剪贴板预览与焦点恢复入口在 `src/desklet/app.py` 的 `wake`/`restore`。

**待实机验证**：在浏览器与编辑器中各完成一次唤起、修改文本、发送、隐藏和恢复；Windows 托盘图标与 `RegisterHotKey` 实际注册；最小 Windows 测试包在目标机器上的 Qt 运行依赖。
