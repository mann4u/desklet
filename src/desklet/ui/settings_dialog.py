"""设置对话框：快捷键改键、默认服务与冲突提示。"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from ..core.models import ServiceConfig


class SettingsDialog(QDialog):
    """返回用户确认后的设置值；未确认时不修改任何状态。"""

    def __init__(
        self,
        *,
        hotkey: str,
        hotkey_warning: str | None,
        default_service_id: str | None,
        services: dict[str, ServiceConfig],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Desklet 设置")
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self._hotkey_edit = QLineEdit(hotkey, self)
        self._hotkey_edit.setPlaceholderText("例如 Ctrl+Alt+Space")
        form.addRow("唤起快捷键", self._hotkey_edit)

        self._service_combo = QComboBox(self)
        for service in services.values():
            self._service_combo.addItem(service.name, service.id)
        if default_service_id is not None:
            index = self._service_combo.findData(default_service_id)
            if index >= 0:
                self._service_combo.setCurrentIndex(index)
        form.addRow("默认服务", self._service_combo)
        layout.addLayout(form)

        self._warning_label = QLabel(self)
        self._warning_label.setWordWrap(True)
        layout.addWidget(self._warning_label)
        self.set_warning(hotkey_warning)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def set_warning(self, message: str | None) -> None:
        self._warning_label.setText(message or "")
        self._warning_label.setVisible(bool(message))

    @property
    def hotkey(self) -> str:
        return self._hotkey_edit.text().strip()

    @property
    def default_service_id(self) -> str | None:
        data = self._service_combo.currentData()
        return str(data) if data is not None else None
