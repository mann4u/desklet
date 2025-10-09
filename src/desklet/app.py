"""应用入口：组装窗口、托盘、快捷键、后台线程、SQLite 与凭据访问。"""

from __future__ import annotations

import sys
from typing import Any

from PySide6.QtWidgets import QApplication, QMessageBox

from .backend import BackendWorker
from .core.credentials import CredentialStore, EnvCredentialStore
from .core.diagnostics import DiagnosticsLogger
from .core.service_registry import (
    ServiceRegistry,
    ServiceRegistryError,
    check_connection,
)
from .core.services import DEFAULT_SERVICES
from .providers.openai_compat import OpenAICompatProvider
from .storage.db import StorageError
from .storage.repository import SqliteStorage
from .storage.settings_store import SettingsStore, default_app_data_dir
from .ui.controller import AppController
from .ui.floating_window import FloatingWindow
from .ui.history_dialog import HistoryDialog
from .ui.service_settings_dialog import ServiceSettingsDialog
from .ui.settings_dialog import SettingsDialog
from .ui.tray import TrayController
from .windows.hotkey import NullHotkeyBackend
from .windows.single_instance import (
    ForegroundWindowTracker,
    acquire_single_instance,
    release_single_instance,
)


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
        self._services = dict(DEFAULT_SERVICES)
        self._credentials = build_credential_store()
        self._registry = ServiceRegistry(self._storage, self._credentials)
        self._diagnostics = DiagnosticsLogger(self._data_dir / "diagnostics.log")

        self._worker = BackendWorker(
            provider=OpenAICompatProvider(),
            credentials=self._credentials,
            services=self._services,
            on_event=self._diagnostics.handle_event,
            default_service_id=self._settings.default_service_id,
            storage=self._storage,
            idle_timeout=30.0,
        )
        try:
            self._worker.start()
            self._bootstrap()
        except BaseException:
            self._worker.stop()
            raise

        self._controller = AppController(self._worker)
        self._window = FloatingWindow(self._controller, self._services)
        self._history = HistoryDialog()
        self._tray = TrayController()
        self._hotkey_backend = build_hotkey_backend()
        self._hotkey_warning: str | None = None
        self._shutdown_done = False

        self._window.hidden.connect(self._on_window_hidden)
        self._window.history_requested.connect(self.open_history)
        self._window.settings_requested.connect(self.open_service_settings)
        self._tray.wake_requested.connect(self.wake)
        self._tray.restore_requested.connect(self.restore)
        self._tray.settings_requested.connect(self.open_settings)
        self._tray.service_settings_requested.connect(self.open_service_settings)
        self._tray.quit_requested.connect(self.quit)
        self._history.open_requested.connect(self.open_conversation)
        self._history.delete_requested.connect(self.delete_conversation)
        self._controller.history_loaded.connect(self._on_history_loaded)
        self._controller.services_updated.connect(self._on_services_updated)
        self._controller.service_tested.connect(self._on_service_tested)
        self._controller.notification.connect(self._tray.notify)
        self._tray.show()
        self.register_hotkey()

    def _bootstrap(self) -> None:
        """在后台线程读取并补齐服务配置与默认服务。"""

        async def action() -> tuple[dict[str, Any], str | None]:
            stored = self._storage.list_services()
            for service in DEFAULT_SERVICES.values():
                if service.id not in stored:
                    self._storage.upsert_service(service)
                    stored[service.id] = service
            self._services.clear()
            self._services.update(stored)
            default_id = (
                self._settings.default_service_id
                or self._storage.get_setting("default_service_id")
                or next(iter(stored), None)
            )
            coordinator = self._worker.coordinator
            coordinator.services = self._services
            coordinator.default_service_id = default_id
            return stored, default_id

        _stored, default_id = self._worker.call(action())
        if default_id is not None:
            self._settings.default_service_id = default_id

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
        self._controller.load_history()

    def _on_history_loaded(self, history: object, active_id: object) -> None:
        conversations = list(history) if isinstance(history, list) else []
        self._history.set_conversations(conversations)
        busy = {str(active_id)} if active_id is not None else set()
        self._history.set_busy_ids(busy)
        self._history.show()
        self._history.raise_()

    def delete_conversation(self, conversation_id: str) -> None:
        self._controller.delete_conversation(conversation_id)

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
        self._controller.set_default_service(self._settings.default_service_id)
        self.register_hotkey()

    def open_service_settings(self) -> None:
        dialog = ServiceSettingsDialog(dict(self._services), parent=self._window)
        dialog.save_requested.connect(self._save_service)
        dialog.test_requested.connect(self._test_service)
        dialog.exec()

    def _save_service(self, payload: dict) -> None:
        service_id = str(payload.get("id") or "").strip()
        secret = str(payload.get("secret") or "")
        existing = bool(service_id) and service_id in self._services

        async def action() -> tuple[Any, dict[str, Any], str | None]:
            if existing:
                updated = self._registry.update(
                    service_id,
                    name=payload.get("name"),
                    base_url=payload.get("base_url"),
                    model=payload.get("model"),
                    credential_index=payload.get("credential_index"),
                    enabled=bool(payload.get("enabled", True)),
                )
            else:
                updated = self._registry.create(
                    service_id=service_id,
                    name=str(payload.get("name") or ""),
                    base_url=str(payload.get("base_url") or ""),
                    model=str(payload.get("model") or ""),
                    credential_index=str(payload.get("credential_index") or ""),
                    enabled=bool(payload.get("enabled", True)),
                )
            if secret and not self._registry.set_secret(updated.credential_index, secret):
                raise ServiceRegistryError(
                    "凭据写入失败：请重新配置密钥，密钥不会保存到普通文件"
                )
            services = self._registry.list_services()
            coordinator = self._worker.coordinator
            coordinator.services = services
            new_default: str | None = None
            if updated.id != service_id and coordinator.default_service_id == service_id:
                new_default = updated.id
                coordinator.set_default_service(new_default)
            return updated, services, new_default

        self._worker.submit(
            action(),
            done=lambda result: self._controller.services_updated.emit(*result),
            error=lambda exc: self._controller.notification.emit(
                "Desklet 保存失败", str(exc)
            ),
        )

    def _on_services_updated(
        self, updated: object, services: object, new_default: object
    ) -> None:
        if isinstance(services, dict):
            self._services.clear()
            self._services.update(services)
        self._window.set_services(self._services)
        if isinstance(new_default, str):
            self._settings.default_service_id = new_default
            self._settings_store.save(self._settings)
        name = getattr(updated, "name", "")
        self._tray.notify("Desklet", f"已保存服务：{name}")

    def _test_service(self, service_id: str) -> None:
        async def action() -> tuple[bool, str | None]:
            service = self._registry.get(service_id)
            if service is None:
                return False, "服务配置不存在"
            return await check_connection(
                self._worker.provider, service, self._credentials
            )

        self._worker.submit(
            action(),
            done=lambda result: self._controller.service_tested.emit(*result),
            error=lambda exc: self._controller.notification.emit(
                "Desklet 连接测试失败", str(exc)
            ),
        )

    def _on_service_tested(self, ok: bool, message: object) -> None:
        self._tray.notify(
            "Desklet 连接测试",
            "连接成功" if ok else f"连接失败：{message}",
        )

    def shutdown(self) -> None:
        """停止后台线程并释放快捷键；可重复调用。"""
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self._hotkey_backend.unregister()
        self._tray.hide()
        self._worker.stop()
        self._window.close()

    def quit(self) -> None:
        """显式退出：释放快捷键、停止后台线程并退出应用。"""
        self.shutdown()
        self._app.quit()


def main() -> int:
    if not acquire_single_instance():
        return 1
    try:
        app = QApplication(sys.argv)
        # 按 Esc 隐藏，只有托盘“退出”才结束应用。
        app.setQuitOnLastWindowClosed(False)
        try:
            desklet = DeskletApp(app)
        except StorageError as exc:
            QMessageBox.critical(
                None,
                "Desklet",
                f"无法打开本地历史：{exc}\n"
                "原文件已保留，请从备份恢复或修复后重试。",
            )
            return 1
        desklet.wake()
        try:
            return app.exec()
        finally:
            desklet.shutdown()
    finally:
        release_single_instance()


if __name__ == "__main__":
    raise SystemExit(main())
