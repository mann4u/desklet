"""浮窗：剪贴板预览、问题输入、服务选择、流式显示、停止与重试。"""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.events import AnswerDelta, CoreEvent, RequestFinished, RequestStarted
from ..core.models import (
    RETRYABLE_KINDS,
    Conversation,
    FailureKind,
    MessageStatus,
    RequestStatus,
    ServiceConfig,
)
from .controller import AppController

_STATUS_TEXT = {
    MessageStatus.GENERATING: "生成中…",
    MessageStatus.COMPLETED: "已完成",
    MessageStatus.TRUNCATED: "已截断：回答不完整",
    MessageStatus.STOPPED: "已停止",
    MessageStatus.INTERRUPTED: "已中断",
    MessageStatus.FAILED: "请求失败",
}


@dataclass
class _Block:
    role: str
    text: str
    status: MessageStatus
    message_id: str
    request_id: str | None = None
    detail: str | None = None
    failure_kind: FailureKind | None = None


@dataclass
class _ViewState:
    conversation_id: str | None = None
    service_id: str | None = None
    blocks: list[_Block] = field(default_factory=list)
    active_request_id: str | None = None
    active_answer_message_id: str | None = None


class FloatingWindow(QWidget):
    """单窗口浮窗。所有显示更新都来自核心事件，界面只渲染匹配的请求。"""

    history_requested = Signal()
    settings_requested = Signal()
    hidden = Signal()

    def __init__(
        self,
        controller: AppController,
        services: dict[str, ServiceConfig],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        self._services = services
        self._state = _ViewState()
        self.setWindowTitle("Desklet")
        self.resize(520, 620)

        self._build_ui()
        self._connect()

    # ---------------------------------------------------------------- 构建

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        self._service_combo = QComboBox(self)
        for service in self._services.values():
            self._service_combo.addItem(service.name, service.id)
        layout.addWidget(self._service_combo)

        layout.addWidget(QLabel("剪贴板预览（可移除）", self))
        self._context_edit = QPlainTextEdit(self)
        self._context_edit.setPlaceholderText("来自剪贴板的文本，可编辑或清空")
        self._context_edit.setMaximumHeight(110)
        layout.addWidget(self._context_edit)

        layout.addWidget(QLabel("问题", self))
        self._question_edit = QPlainTextEdit(self)
        self._question_edit.setPlaceholderText("输入问题，Ctrl+Enter 发送")
        self._question_edit.setMaximumHeight(90)
        layout.addWidget(self._question_edit)

        self._transcript = QPlainTextEdit(self)
        self._transcript.setReadOnly(True)
        layout.addWidget(self._transcript, 1)

        self._status_label = QLabel("就绪", self)
        layout.addWidget(self._status_label)

        self._hotkey_label = QLabel("", self)
        self._hotkey_label.setWordWrap(True)
        layout.addWidget(self._hotkey_label)

        self._save_warning_label = QLabel("", self)
        self._save_warning_label.setWordWrap(True)
        self._save_warning_label.setVisible(False)
        layout.addWidget(self._save_warning_label)

        buttons = QHBoxLayout()
        self._send_button = QPushButton("发送", self)
        self._stop_button = QPushButton("停止", self)
        self._retry_button = QPushButton("重试", self)
        self._new_button = QPushButton("新对话", self)
        self._history_button = QPushButton("历史", self)
        self._settings_button = QPushButton("设置", self)
        self._copy_button = QPushButton("复制全部", self)
        self._copy_button.setVisible(False)
        for button in (
            self._send_button,
            self._stop_button,
            self._retry_button,
            self._new_button,
            self._history_button,
            self._settings_button,
            self._copy_button,
        ):
            buttons.addWidget(button)
        layout.addLayout(buttons)

    def _connect(self) -> None:
        self._controller.core_event.connect(self._on_core_event)
        self._controller.conversation_opened.connect(self._on_conversation_opened)
        self._controller.action_failed.connect(self._on_action_failed)
        self._send_button.clicked.connect(self._on_send_clicked)
        self._stop_button.clicked.connect(self._controller.stop)
        self._retry_button.clicked.connect(self._on_retry_clicked)
        self._new_button.clicked.connect(self._controller.new_draft)
        self._history_button.clicked.connect(self.history_requested.emit)
        self._settings_button.clicked.connect(self.settings_requested.emit)
        self._copy_button.clicked.connect(self._on_copy_clicked)
        self._question_edit.textChanged.connect(self._on_draft_changed)
        self._context_edit.textChanged.connect(self._on_draft_changed)
        QShortcut(QKeySequence("Ctrl+Return"), self, self._on_send_clicked)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self._hide_with_signal)
        self._refresh_controls()

    def set_hotkey_warning(self, message: str | None) -> None:
        """冲突或未注册时在窗口内显示提示，托盘入口仍然可用。"""
        self._hotkey_label.setText(message or "")
        self._hotkey_label.setVisible(bool(message))

    def refresh_clipboard_preview(self) -> None:
        """新建草稿时按需读取剪贴板文本，作为可移除预览。"""
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            self._context_edit.setPlainText(clipboard.text())

    def reset_draft_inputs(self) -> None:
        self._question_edit.setPlainText("")
        self._context_edit.setPlainText("")

    def set_services(self, services: dict[str, ServiceConfig]) -> None:
        """服务配置变更后刷新下拉框，保留当前选择。"""
        self._services = dict(services)
        current = self._service_combo.currentData()
        self._service_combo.blockSignals(True)
        self._service_combo.clear()
        for service in self._services.values():
            self._service_combo.addItem(service.name, service.id)
        index = self._service_combo.findData(current)
        if index >= 0:
            self._service_combo.setCurrentIndex(index)
        self._service_combo.blockSignals(False)

    def set_service_locked(self, locked: bool) -> None:
        """已绑定服务的对话不允许在界面上改服务。"""
        self._service_combo.setEnabled(not locked)

    def set_save_warning(self, message: str | None) -> None:
        """保存失败时明确提示未保存，并提供复制入口。"""
        self._save_warning_label.setText(message or "")
        self._save_warning_label.setVisible(bool(message))
        self._copy_button.setVisible(bool(message))

    def _hide_with_signal(self) -> None:
        """Esc 隐藏：通知上层恢复焦点，并保留当前状态与草稿。"""
        self.hide()
        self.hidden.emit()

    def _on_draft_changed(self) -> None:
        if self._state.conversation_id is None:
            return
        self._controller.set_draft(
            self._state.conversation_id,
            text=self._question_edit.toPlainText(),
            context=self._context_edit.toPlainText(),
        )

    def _on_copy_clicked(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._transcript.toPlainText())

    # ---------------------------------------------------------------- 动作

    def _on_send_clicked(self) -> None:
        if self._state.active_request_id is not None or self._state.conversation_id is None:
            return
        question = self._question_edit.toPlainText()
        context = self._context_edit.toPlainText()
        service_id = self._service_combo.currentData()
        self._controller.send(
            self._state.conversation_id,
            question,
            context=context,
            service_id=service_id,
        )

    def _last_assistant_block(self) -> _Block | None:
        for block in reversed(self._state.blocks):
            if block.role == "assistant":
                return block
        return None

    def _on_retry_clicked(self) -> None:
        if self._state.conversation_id is None or self._state.active_request_id is not None:
            return
        block = self._last_assistant_block()
        if block is not None and _is_retryable(block):
            self._controller.retry(self._state.conversation_id, block.message_id)

    def _on_conversation_opened(self, conversation: Conversation) -> None:
        self._state = _ViewState(
            conversation_id=conversation.id,
            service_id=conversation.service_id,
            blocks=[
                _Block(
                    role=message.role.value,
                    text=message.text,
                    status=message.status,
                    message_id=message.id,
                    request_id=message.request_id,
                    detail=message.error_detail,
                    failure_kind=message.failure_kind,
                )
                for message in conversation.messages
            ],
        )
        for block in reversed(self._state.blocks):
            if block.role == "assistant" and block.status is MessageStatus.GENERATING:
                # 重新打开生成中的对话：恢复活动请求，增量与停止继续生效。
                self._state.active_request_id = block.request_id
                self._state.active_answer_message_id = block.message_id
                break
        if conversation.service_id is not None:
            index = self._service_combo.findData(conversation.service_id)
            if index >= 0:
                self._service_combo.setCurrentIndex(index)
            else:
                # 原服务已被删除：仍显示原服务标识，且不自动改绑到其他服务。
                self._service_combo.addItem(
                    f"{conversation.service_id}（已删除）", conversation.service_id
                )
                self._service_combo.setCurrentIndex(self._service_combo.count() - 1)
        self._question_edit.setPlainText(conversation.draft_text)
        self.set_service_locked(conversation.bound)
        context = conversation.draft_context
        if not conversation.messages and not context:
            # 新建草稿：按需读取剪贴板文本作为可移除的预览。
            clipboard = QApplication.clipboard()
            context = clipboard.text() if clipboard is not None else ""
        self._context_edit.setPlainText(context)
        self._render()

    def _on_action_failed(self, action: str, message: str) -> None:
        self._status_label.setText(f"操作未完成（{action}）：{message}")
        self._refresh_controls()

    def _on_core_event(self, event: CoreEvent) -> None:
        if isinstance(event, RequestStarted):
            self._handle_started(event)
        elif isinstance(event, AnswerDelta):
            self._handle_delta(event)
        elif isinstance(event, RequestFinished):
            self._handle_finished(event)
        self._render()

    def _handle_started(self, event: RequestStarted) -> None:
        if event.conversation_id != self._state.conversation_id:
            return
        self._state.active_request_id = event.request_id
        self._state.active_answer_message_id = event.answer_message_id
        if not event.retry:
            self._state.blocks.append(
                _Block(role="user", text=event.question, status=MessageStatus.COMPLETED,
                       message_id="")
            )
        self._state.blocks.append(
            _Block(
                role="assistant",
                text="",
                status=MessageStatus.GENERATING,
                message_id=event.answer_message_id,
                request_id=event.request_id,
            )
        )
        self._question_edit.setPlainText("")
        self._context_edit.setPlainText("")

    def _handle_delta(self, event: AnswerDelta) -> None:
        if event.request_id != self._state.active_request_id:
            return
        if event.conversation_id != self._state.conversation_id:
            return
        block = self._find_block(message_id=self._state.active_answer_message_id)
        if block is None or block.status is not MessageStatus.GENERATING:
            return
        block.text += event.text

    def _handle_finished(self, event: RequestFinished) -> None:
        if event.request_id != self._state.active_request_id:
            return
        block = self._find_block(message_id=self._state.active_answer_message_id)
        if block is not None:
            block.status = MessageStatus(event.status.value)
            block.detail = event.detail
            block.failure_kind = event.failure_kind
        self._state.active_request_id = None
        self._state.active_answer_message_id = None
        self._status_label.setText(_status_line(event))
        self.set_service_locked(True)
        if event.save_failed:
            # 保存失败：明确显示未保存，并提供复制入口。
            self.set_save_warning("回答未能保存到本地历史，请复制后保留。")
        else:
            self.set_save_warning(None)

    def _find_block(self, *, message_id: str | None) -> _Block | None:
        if message_id is None:
            return None
        for block in self._state.blocks:
            if block.message_id == message_id:
                return block
        return None

    # ---------------------------------------------------------------- 渲染

    def _render(self) -> None:
        lines: list[str] = []
        for block in self._state.blocks:
            speaker = "你" if block.role == "user" else "助手"
            suffix = ""
            if block.role == "assistant" and block.status is not MessageStatus.COMPLETED:
                suffix = f"（{_STATUS_TEXT.get(block.status, block.status.value)}）"
            lines.append(f"{speaker}：{block.text}{suffix}")
            if block.detail and block.role == "assistant":
                lines.append(f"  ↳ {block.detail}")
        self._transcript.setPlainText("\n\n".join(lines))
        self._refresh_controls()

    def _refresh_controls(self) -> None:
        busy = self._state.active_request_id is not None
        self._send_button.setEnabled(not busy and self._state.conversation_id is not None)
        self._stop_button.setEnabled(busy)
        last = self._last_assistant_block()
        retryable = last is not None and _is_retryable(last)
        self._retry_button.setEnabled(not busy and retryable)


def _is_retryable(block: _Block) -> bool:
    if block.role != "assistant":
        return False
    if block.status in (
        MessageStatus.TRUNCATED,
        MessageStatus.STOPPED,
        MessageStatus.INTERRUPTED,
    ):
        return True
    if block.status is MessageStatus.FAILED:
        return block.failure_kind in RETRYABLE_KINDS
    return False


def _status_line(event: RequestFinished) -> str:
    if event.status is RequestStatus.COMPLETED:
        return "已完成"
    if event.status is RequestStatus.TRUNCATED:
        return "已截断：回答不完整"
    if event.status is RequestStatus.STOPPED:
        return "已停止，保留已收到的文字"
    if event.status is RequestStatus.INTERRUPTED:
        return event.detail or "已中断，可手动重试"
    return event.detail or "请求失败"
