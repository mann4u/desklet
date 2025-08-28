"""界面层测试（离屏）：流式显示、停止、重试与错误提示。"""

from __future__ import annotations

import time

import pytest
from PySide6.QtWidgets import QApplication

from desklet.backend import BackendWorker
from desklet.core.credentials import InMemoryCredentialStore
from desklet.core.models import FailureKind, ServiceConfig
from desklet.providers.errors import ProviderError
from desklet.providers.mock import ScriptedChunk, ScriptedProvider, ScriptedTurn
from desklet.ui.controller import AppController
from desklet.ui.floating_window import FloatingWindow


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def _services() -> dict[str, ServiceConfig]:
    return {
        "deepseek": ServiceConfig(
            id="deepseek",
            name="DeepSeek",
            base_url="https://api.deepseek.com/v1",
            model="deepseek-chat",
            credential_index="deepseek",
        )
    }


def _pump(qapp: QApplication, predicate, timeout: float = 3.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        qapp.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    qapp.processEvents()
    return predicate()


def _build(qapp: QApplication, turns: list[ScriptedTurn], secrets=None):
    provider = ScriptedProvider(turns=turns)
    worker = BackendWorker(
        provider=provider,
        credentials=InMemoryCredentialStore(
            secrets if secrets is not None else {"deepseek": "k"}
        ),
        services=_services(),
        on_event=lambda _event: None,
        default_service_id="deepseek",
    )
    worker.start()
    controller = AppController(worker)
    window = FloatingWindow(controller, _services())
    return worker, controller, window, provider


def test_streaming_answer_visible_before_completion(qapp: QApplication) -> None:
    worker, controller, window, _provider = _build(
        qapp,
        [
            ScriptedTurn(
                chunks=[
                    ScriptedChunk(text="首段", delay=0.0),
                    ScriptedChunk(text="尾段", delay=0.3, finish_reason="stop"),
                ]
            )
        ],
    )
    try:
        controller.new_draft()
        assert _pump(qapp, lambda: window._state.conversation_id is not None)
        window._question_edit.setPlainText("问题")
        window._on_send_clicked()

        assert _pump(qapp, lambda: "首段" in window._transcript.toPlainText())
        # 首段可见时仍处于生成中
        assert window._state.active_request_id is not None
        assert window._stop_button.isEnabled() is True
        assert window._send_button.isEnabled() is False

        assert _pump(
            qapp,
            lambda: window._state.active_request_id is None
            and "尾段" in window._transcript.toPlainText(),
        )
        assert "已完成" in window._status_label.text()
        assert window._send_button.isEnabled() is True
    finally:
        window.close()
        worker.stop()


def test_stop_while_waiting_for_first_chunk(qapp: QApplication) -> None:
    worker, controller, window, _provider = _build(
        qapp,
        [ScriptedTurn(chunks=[ScriptedChunk(text="迟到", delay=5.0, finish_reason="stop")])],
    )
    try:
        controller.new_draft()
        assert _pump(qapp, lambda: window._state.conversation_id is not None)
        window._question_edit.setPlainText("问题")
        window._on_send_clicked()
        assert _pump(qapp, lambda: window._state.active_request_id is not None)

        window._stop_button.click()
        assert _pump(qapp, lambda: window._state.active_request_id is None)
        assert "已停止" in window._transcript.toPlainText()
        assert window._send_button.isEnabled() is True
    finally:
        window.close()
        worker.stop()


def test_repeated_send_click_creates_one_request(qapp: QApplication) -> None:
    worker, controller, window, provider = _build(
        qapp,
        [
            ScriptedTurn(
                chunks=[
                    ScriptedChunk(text="a", delay=0.1),
                    ScriptedChunk(text="b", delay=0.1, finish_reason="stop"),
                ]
            )
        ],
    )
    try:
        controller.new_draft()
        assert _pump(qapp, lambda: window._state.conversation_id is not None)
        window._question_edit.setPlainText("问题")
        for _ in range(3):
            window._on_send_clicked()
            qapp.processEvents()
        assert _pump(
            qapp,
            lambda: len(provider.calls) == 1
            and window._state.active_request_id is None
            and any(b.role == "assistant" and b.text == "ab" for b in window._state.blocks),
        )
        assert len(provider.calls) == 1
        users = [b for b in window._state.blocks if b.role == "user"]
        assert len(users) == 1
    finally:
        window.close()
        worker.stop()


def test_failure_shows_message_and_allows_retry(qapp: QApplication) -> None:
    worker, controller, window, provider = _build(
        qapp,
        [
            ScriptedTurn(error=ProviderError(FailureKind.CONNECTION, "连接失败")),
            ScriptedTurn(chunks=[ScriptedChunk(text="重试成功", finish_reason="stop")]),
        ],
    )
    try:
        controller.new_draft()
        assert _pump(qapp, lambda: window._state.conversation_id is not None)
        window._question_edit.setPlainText("问题")
        window._on_send_clicked()
        assert _pump(
            qapp,
            lambda: len(provider.calls) == 1
            and window._state.active_request_id is None
            and any(b.role == "assistant" for b in window._state.blocks),
        )
        assert "已中断" in window._transcript.toPlainText()
        assert window._retry_button.isEnabled() is True

        window._retry_button.click()
        assert _pump(
            qapp,
            lambda: window._state.active_request_id is None
            and "重试成功" in window._transcript.toPlainText(),
        )
        assert len(provider.calls) == 2
        # 重试不重复插入用户消息；重试成功后不再提供重试入口
        users = [b for b in window._state.blocks if b.role == "user"]
        assert len(users) == 1
        assert window._retry_button.isEnabled() is False
    finally:
        window.close()
        worker.stop()


def test_missing_credential_reports_error_without_freezing(qapp: QApplication) -> None:
    worker, controller, window, provider = _build(
        qapp, [], secrets={}
    )
    try:
        controller.new_draft()
        assert _pump(qapp, lambda: window._state.conversation_id is not None)
        window._question_edit.setPlainText("问题")
        window._on_send_clicked()
        assert _pump(qapp, lambda: "凭据" in window._status_label.text())
        assert provider.calls == []
    finally:
        window.close()
        worker.stop()


def test_reopening_generating_conversation_restores_active_request(qapp: QApplication) -> None:
    worker, controller, window, _provider = _build(
        qapp,
        [
            ScriptedTurn(
                chunks=[
                    ScriptedChunk(text="慢回答", delay=0.4, finish_reason="stop"),
                ]
            )
        ],
    )
    try:
        controller.new_draft()
        assert _pump(qapp, lambda: window._state.conversation_id is not None)
        conversation_id = window._state.conversation_id
        window._question_edit.setPlainText("慢问题")
        window._on_send_clicked()
        assert _pump(qapp, lambda: window._state.active_request_id is not None)
        controller.new_draft()
        assert _pump(qapp, lambda: window._state.conversation_id != conversation_id)
        controller.open_conversation(str(conversation_id))  # type: ignore[arg-type]
        assert _pump(qapp, lambda: window._state.conversation_id == conversation_id)
        assert window._state.active_request_id is not None
        assert window._stop_button.isEnabled() is True
        assert window._send_button.isEnabled() is False
        assert _pump(qapp, lambda: "慢回答" in window._transcript.toPlainText(), 3.0)
        assert window._state.active_request_id is None
        assert "已完成" in window._status_label.text()
    finally:
        window.close()
        worker.stop()


def test_new_draft_clipboard_preview_does_not_leak_into_previous_draft(qapp: QApplication) -> None:
    worker, controller, window, _provider = _build(qapp, [])
    try:
        controller.new_draft()
        assert _pump(qapp, lambda: window._state.conversation_id is not None)
        first_id = window._state.conversation_id
        assert first_id is not None
        window._context_edit.setPlainText("旧对话预览")
        window._on_draft_changed()
        assert _pump(
            qapp,
            lambda: worker.coordinator.conversations[first_id].draft_context == "旧对话预览",
        )
        QApplication.clipboard().setText("新对话剪贴板")
        controller.new_draft()
        assert _pump(qapp, lambda: window._state.conversation_id != first_id)
        assert window._context_edit.toPlainText() == "新对话剪贴板"
        assert worker.coordinator.conversations[first_id].draft_context == "旧对话预览"
    finally:
        window.close()
        worker.stop()
