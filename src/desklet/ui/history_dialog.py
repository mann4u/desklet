"""历史列表与手动删除界面。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.models import Conversation, Role


class HistoryDialog(QWidget):
    """显示本地历史；支持打开与整段删除（含生成中确认）。"""

    open_requested = Signal(str)
    delete_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Desklet 历史")
        self.resize(420, 480)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("本地历史（长期保留，手动删除）", self))
        self._list = QListWidget(self)
        layout.addWidget(self._list, 1)
        buttons = QHBoxLayout()
        self._open_button = QPushButton("打开", self)
        self._delete_button = QPushButton("删除", self)
        buttons.addWidget(self._open_button)
        buttons.addWidget(self._delete_button)
        layout.addLayout(buttons)
        self._open_button.clicked.connect(self._on_open)
        self._delete_button.clicked.connect(self._on_delete)
        self._conversations: list[Conversation] = []
        self._busy_ids: set[str] = set()

    def set_conversations(self, conversations: list[Conversation]) -> None:
        self._conversations = list(conversations)
        self._list.clear()
        for conversation in self._conversations:
            title = _conversation_title(conversation)
            item = QListWidgetItem(f"{title}")
            item.setData(Qt.ItemDataRole.UserRole, conversation.id)
            self._list.addItem(item)

    def set_busy_ids(self, ids: set[str]) -> None:
        self._busy_ids = set(ids)

    def _selected_id(self) -> str | None:
        item = self._list.currentItem()
        if item is None:
            return None
        return str(item.data(Qt.ItemDataRole.UserRole))

    def _on_open(self) -> None:
        conversation_id = self._selected_id()
        if conversation_id is not None:
            self.open_requested.emit(conversation_id)

    def _on_delete(self) -> None:
        conversation_id = self._selected_id()
        if conversation_id is None:
            return
        conversation = next(
            (c for c in self._conversations if c.id == conversation_id), None
        )
        if conversation is None:
            return
        title = _conversation_title(conversation)
        if conversation_id in self._busy_ids:
            answer = QMessageBox.question(
                self,
                "正在生成",
                f"「{title}」正在生成。请选择：取消删除，或停止生成后删除。",
                QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Ok,
            )
            if answer not in (
                QMessageBox.StandardButton.Ok,
                QMessageBox.StandardButton.Yes,
            ):
                return
        confirm = QMessageBox.question(
            self,
            "确认删除",
            f"将删除本地对话「{title}」及其消息与生成记录。\n"
            "服务配置与密钥会保留；已导出的文件与备份不在此范围。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm == QMessageBox.StandardButton.Yes:
            self.delete_requested.emit(conversation_id)


def _conversation_title(conversation: Conversation) -> str:
    for message in conversation.messages:
        if message.role is Role.USER and message.text.strip():
            return message.text.strip().splitlines()[0][:60]
    return "（空白草稿）"
