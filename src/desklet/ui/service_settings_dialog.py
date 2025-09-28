"""服务配置界面：自定义地址、模型、密钥与连接测试。"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.models import ServiceConfig


class ServiceSettingsDialog(QDialog):
    """编辑一个服务配置；密钥只写凭据存储，不显示原文。"""

    test_requested = Signal(str)
    save_requested = Signal(dict)

    def __init__(
        self,
        services: dict[str, ServiceConfig],
        *,
        current_id: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Desklet 服务设置")
        self._services = services
        layout = QVBoxLayout(self)

        self._service_combo = QComboBox(self)
        for service in services.values():
            self._service_combo.addItem(service.name, service.id)
        self._service_combo.addItem("＋ 新建服务", None)
        layout.addWidget(self._service_combo)

        form = QFormLayout()
        self._id_edit = QLineEdit(self)
        self._id_edit.setPlaceholderText("服务标识（新建时填写）")
        self._name_edit = QLineEdit(self)
        self._base_url_edit = QLineEdit(self)
        self._base_url_edit.setPlaceholderText("https://api.example.com/v1")
        self._model_edit = QLineEdit(self)
        self._credential_edit = QLineEdit(self)
        self._credential_edit.setPlaceholderText("凭据索引（只保存索引）")
        self._secret_edit = QLineEdit(self)
        self._secret_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._secret_edit.setPlaceholderText("密钥（写入凭据管理器，不保存到配置）")
        self._enabled_check = QCheckBox("启用该服务", self)
        self._enabled_check.setChecked(True)
        for label, widget in (
            ("服务标识", self._id_edit),
            ("显示名称", self._name_edit),
            ("接口地址", self._base_url_edit),
            ("模型", self._model_edit),
            ("凭据索引", self._credential_edit),
            ("密钥", self._secret_edit),
        ):
            form.addRow(label, widget)
        form.addRow("", self._enabled_check)
        layout.addLayout(form)

        self._status_label = QLabel("", self)
        self._status_label.setWordWrap(True)
        layout.addWidget(self._status_label)

        test_row = QHBoxLayout()
        self._test_button = QPushButton("连接测试（固定短句）", self)
        test_row.addWidget(self._test_button)
        layout.addLayout(test_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._service_combo.currentIndexChanged.connect(self._on_service_changed)
        self._test_button.clicked.connect(self._on_test)
        if current_id is not None:
            index = self._service_combo.findData(current_id)
            if index >= 0:
                self._service_combo.setCurrentIndex(index)
        self._on_service_changed()

    def _on_service_changed(self) -> None:
        service_id = self._service_combo.currentData()
        service = self._services.get(str(service_id)) if service_id is not None else None
        if service is None:
            self._id_edit.setEnabled(True)
            self._id_edit.clear()
            self._name_edit.clear()
            self._base_url_edit.clear()
            self._model_edit.clear()
            self._credential_edit.clear()
            self._enabled_check.setChecked(True)
        else:
            self._id_edit.setEnabled(False)
            self._id_edit.setText(service.id)
            self._name_edit.setText(service.name)
            self._base_url_edit.setText(service.base_url)
            self._model_edit.setText(service.model)
            self._credential_edit.setText(service.credential_index)
            self._enabled_check.setChecked(service.enabled)
        self._secret_edit.clear()
        self._status_label.setText("")

    def set_status(self, message: str) -> None:
        self._status_label.setText(message)

    def _on_test(self) -> None:
        service_id = self._service_combo.currentData()
        if service_id is None:
            self.set_status("请先保存服务配置后再测试")
            return
        self.test_requested.emit(str(service_id))

    def _on_save(self) -> None:
        payload = {
            "id": self._id_edit.text().strip(),
            "name": self._name_edit.text().strip(),
            "base_url": self._base_url_edit.text().strip(),
            "model": self._model_edit.text().strip(),
            "credential_index": self._credential_edit.text().strip(),
            "secret": self._secret_edit.text(),
            "enabled": self._enabled_check.isChecked(),
        }
        self.save_requested.emit(payload)
