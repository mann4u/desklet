"""托盘图标与菜单：常驻入口、唤起、恢复、设置与显式退出。"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction, QIcon, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon


def _fallback_icon() -> QIcon:
    pixmap = QPixmap(32, 32)
    pixmap.fill()
    return QIcon(pixmap)


class TrayController(QObject):
    """托盘只做入口与信号转发，业务动作由主窗口/控制器执行。"""

    wake_requested = Signal()
    restore_requested = Signal()
    settings_requested = Signal()
    service_settings_requested = Signal()
    quit_requested = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._tray = QSystemTrayIcon(_fallback_icon(), self)
        self._tray.setToolTip("Desklet")
        menu = QMenu()
        self._wake_action = QAction("唤起新草稿", menu)
        self._restore_action = QAction("恢复最近对话", menu)
        self._settings_action = QAction("设置…", menu)
        self._service_settings_action = QAction("服务设置…", menu)
        self._quit_action = QAction("退出", menu)
        self._wake_action.triggered.connect(self.wake_requested)
        self._restore_action.triggered.connect(self.restore_requested)
        self._settings_action.triggered.connect(self.settings_requested)
        self._service_settings_action.triggered.connect(self.service_settings_requested)
        self._quit_action.triggered.connect(self.quit_requested)
        for action in (
            self._wake_action,
            self._restore_action,
            self._settings_action,
            self._service_settings_action,
            self._quit_action,
        ):
            menu.addAction(action)
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._on_activated)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.wake_requested.emit()

    def show(self) -> None:
        self._tray.show()

    def hide(self) -> None:
        self._tray.hide()

    def set_hotkey_hint(self, message: str | None) -> None:
        self._tray.setToolTip(f"Desklet — {message}" if message else "Desklet")

    def notify(self, title: str, message: str) -> None:
        self._tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 4000)
