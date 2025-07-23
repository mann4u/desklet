"""应用入口：组装窗口、托盘、快捷键、后台线程、SQLite 与凭据访问。"""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from .backend import BackendWorker
from .core.credentials import CredentialStore, EnvCredentialStore
from .core.diagnostics import DiagnosticsLogger
from .core.service_registry import ServiceRegistry, check_connection
from .core.services import DEFAULT_SERVICES
from .providers.openai_compat import OpenAICompatProvider
from .storage.repository import SqliteStorage
from .storage.settings_store import SettingsStore, default_app_data_dir
from .ui.controller import AppController
from .ui.floating_window import FloatingWindow
from .ui.history_dialog import HistoryDialog
from .ui.service_settings_dialog import ServiceSettingsDialog
from .ui.settings_dialog import SettingsDialog
from .ui.tray import TrayController
from .windows.hotkey import NullHotkeyBackend
from .windows.single_instance import ForegroundWindowTracker, acquire_single_instance


def build_credential_store() -> CredentialStore:
    """Windows 用凭据管理器；其他平台退到环境变量（仅开发期）。"""
    if sys.platform == "win32":
        from .windows.credentials import WindowsCredentialStore

        return WindowsCredentialStore()
    return EnvCredentialStore()


def build_hotkey_backend():
    if sys.platform == "win32":
        from .windows.hotkey_win32 import WindowsHotkeyBackend

        return WindowsHotkeyBackend()
    return NullHotkeyBackend()


class DeskletApp:
    """把托盘、快捷键、浮窗、历史、服务设置与后台线程接在一起。"""

    def __init__(self, app: QApplication) -> None:
        self._app = app
        self._data_dir = default_app_data_dir()
        self._settings_store = SettingsStore(self._data_dir / "settings.json")
        self._settings = self._settings_store.load()
        self._tracker = ForegroundWindowTracker()

        self._storage = SqliteStorage(self._data_dir / "desklet.db")
        self._storage.open()
        self._services = dict(DEFAULT_SERVICES)
        for service in self._storage.list_services().values():
            self._services[service.id] = service
        for service in self._services.values():
            if service.id not in self._storage.list_services():
                self._storage.upsert_service(service)
        default_service_id = (
            self._settings.default_service_id
            or self._storage.get_setting("default_service_id")
            or next(iter(self._services))
        )
        self._credentials = build_credential_store()
        self._registry = ServiceRegistry(self._storage, self._credentials)
        self._diagnostics = DiagnosticsLogger(self._data_dir / "diagnostics.log")

        self._worker = BackendWorker(
            provider=OpenAICompatProvider(),
            credentials=self._credentials,
            services=self._services,
            on_event=self._diagnostics.handle_event,
            default_service_id=default_service_id,
            storage=self._storage,
            idle_timeout=30.0,
        )
        self._worker.start()

        self._controller = AppController(self._worker)
        self._window = FloatingWindow(self._controller, self._services)
        self._history = HistoryDialog()
        self._tray = TrayController()
        self._hotkey_backend = build_hotkey_backend()
        self._hotkey_warning: str | None = None

        self._window.hidden.connect(self._on_window_hidden)
        self._window.history_requested.connect(self.open_history)
        self._window.settings_requested.connect(self.open_service_settings)
        self._tray.wake_requested.connect(self.wake)
        self._tray.restore_requested.connect(self.restore)
        self._tray.settings_requested.connect(self.open_settings)
        self._tray.quit_requested.connect(self.quit)
        self._history.open_requested.connect(self.open_conversation)
        self._history.delete_requested.connect(self.delete_conversation)
        self._tray.show()
        self.register_hotkey()

    # ---------------------------------------------------------------- 动作

    def register_hotkey(self) -> None:
        result = self._hotkey_backend.register(self._settings.hotkey, self.wake)
        self._hotkey_warning = None if result.registered else result.reason
        self._window.set_hotkey_warning(self._hotkey_warning)
        self._tray.set_hotkey_hint(self._hotkey_warning)
        if self._hotkey_warning:
            self._tray.notify("Desklet 快捷键未注册", self._hotkey_warning)

    def wake(self) -> None:
        """普通唤起：记住前台窗口，打开新草稿并显示。"""
        self._tracker.remember()
        self._controller.new_draft()
        self._window.refresh_clipboard_preview()
        self._window.show()
        self._window.raise_()
        self._window.activateWindow()

    def restore(self) -> None:
        """快捷恢复：定位最近一次实际发送的对话。"""
        self._tracker.remember()
        self._controller.restore_recent()
        self._window.show()
        self._window.raise_()
        self._window.activateWindow()

    def _on_window_hidden(self) -> None:
        """隐藏（Esc 或关闭）后把焦点还给唤起前的窗口。"""
        self._tracker.restore()

    def open_conversation(self, conversation_id: str) -> None:
        self._controller.open_conversation(conversation_id)
        self._window.show()
        self._window.raise_()
        self._window.activateWindow()

    def open_history(self) -> None:
        coordinator = self._worker.coordinator
        self._history.set_conversations(coordinator.history())
        active_id = coordinator.active_conversation_id
        self._history.set_busy_ids({active_id} if active_id is not None else set())
        self._history.show()
        self._history.raise_()

    def delete_conversation(self, conversation_id: str) -> None:
        async def action() -> bool:
            return await self._worker.coordinator.delete_conversation(conversation_id)

        def done(_result: object) -> None:
            self.open_history()

        self._worker.submit(
            action(),
            done=done,
            error=lambda exc: self._tray.notify("Desklet 删除失败", str(exc)),
        )

    def open_settings(self) -> None:
        dialog = SettingsDialog(
            hotkey=self._settings.hotkey,
            hotkey_warning=self._hotkey_warning,
            default_service_id=self._settings.default_service_id,
            services=dict(self._services),
            parent=self._window,
        )
        if dialog.exec() != SettingsDialog.DialogCode.Accepted:
            return
        self._settings.hotkey = dialog.hotkey
        self._settings.default_service_id = dialog.default_service_id
        self._settings_store.save(self._settings)
        self._worker.coordinator.set_default_service(self._settings.default_service_id)
        self.register_hotkey()

    def open_service_settings(self) -> None:
        dialog = ServiceSettingsDialog(dict(self._services), parent=self._window)
        dialog.save_requested.connect(self._save_service)
        dialog.test_requested.connect(self._test_service)
        dialog.exec()

    def _save_service(self, payload: dict) -> None:
        service_id = str(payload.get("id") or "").strip()
        secret = str(payload.get("secret") or "")
        try:
            if service_id and service_id in self._services:
                updated = self._registry.update(
                    service_id,
                    name=payload.get("name"),
                    base_url=payload.get("base_url"),
                    model=payload.get("model"),
                    credential_index=payload.get("credential_index"),
                )
            else:
                updated = self._registry.create(
                    service_id=service_id,
                    name=str(payload.get("name") or ""),
                    base_url=str(payload.get("base_url") or ""),
                    model=str(payload.get("model") or ""),
                    credential_index=str(payload.get("credential_index") or ""),
                )
        except Exception as exc:  # noqa: BLE001 - 配置错误直接提示用户
            self._tray.notify("Desklet 保存失败", str(exc))
            return
        if secret and not self._registry.set_secret(updated.credential_index, secret):
            self._tray.notify("Desklet 凭据写入失败", "请重新配置密钥，密钥不会保存到普通文件")
            return
        self._services.clear()
        self._services.update(self._registry.list_services())
        self._worker.coordinator.services = self._services
        self._window.set_services(self._services)
        self._tray.notify("Desklet", f"已保存服务：{updated.name}")

    def _test_service(self, service_id: str) -> None:
        service = self._registry.get(service_id)
        if service is None:
            return
        provider = self._worker.provider

        async def action() -> tuple[bool, str | None]:
            return await check_connection(provider, service, self._credentials)

        def done(result: object) -> None:
            ok, message = result if isinstance(result, tuple) else (False, "未知结果")
            self._tray.notify(
                "Desklet 连接测试",
                "连接成功" if ok else f"连接失败：{message}",
            )

        self._worker.submit(
            action(),
            done=done,
            error=lambda exc: self._tray.notify("Desklet 连接测试失败", str(exc)),
        )

    def quit(self) -> None:
        """显式退出：释放快捷键、停止后台线程、关闭数据库并退出应用。"""
        self._hotkey_backend.unregister()
        self._tray.hide()
        self._worker.stop()
        self._storage.close()
        self._window.close()
        self._app.quit()


def main() -> int:
    if not acquire_single_instance():
        return 1
    app = QApplication(sys.argv)
    # 按 Esc 隐藏，只有托盘“退出”才结束应用。
    app.setQuitOnLastWindowClosed(False)
    desklet = DeskletApp(app)
    desklet.wake()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
