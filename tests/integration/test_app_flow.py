"""应用级测试：真实界面、后台线程与本地 HTTP 模拟服务的完整流程。"""

from __future__ import annotations

import time

import pytest
from PySide6.QtWidgets import QApplication

from desklet import app as app_module
from desklet.app import DeskletApp
from desklet.core.credentials import InMemoryCredentialStore
from desklet.core.models import ServiceConfig

from ..fixtures.mock_server import MockChunk, MockOpenAIServer, MockTurn


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


@pytest.fixture
def server():
    srv = MockOpenAIServer()
    srv.start()
    yield srv
    srv.stop()


def _pump(qapp: QApplication, predicate, timeout: float = 4.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        qapp.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    qapp.processEvents()
    return predicate()


def _make_app(qapp: QApplication, tmp_path, monkeypatch, server: MockOpenAIServer) -> DeskletApp:
    monkeypatch.setattr(app_module, "default_app_data_dir", lambda: tmp_path)
    monkeypatch.setattr(
        app_module,
        "build_credential_store",
        lambda: InMemoryCredentialStore({"mock": "test-key"}),
    )
    services = {
        "mock": ServiceConfig(
            id="mock",
            name="Mock",
            base_url=server.base_url,
            model="mock-model",
            credential_index="mock",
        )
    }
    monkeypatch.setattr(app_module, "DEFAULT_SERVICES", services)
    return DeskletApp(qapp)


def test_app_streaming_history_diagnostics_and_service_rename(
    qapp: QApplication, tmp_path, monkeypatch, server: MockOpenAIServer
) -> None:
    server.turns.append(
        MockTurn(
            chunks=[
                MockChunk(text="第一段", delay=0.0),
                MockChunk(text="第二段", delay=0.05, finish_reason="stop"),
            ]
        )
    )
    desklet = _make_app(qapp, tmp_path, monkeypatch, server)
    try:
        assert (tmp_path / "desklet.db").exists()
        desklet.wake()
        window = desklet._window
        assert _pump(qapp, lambda: window._state.conversation_id is not None)
        conversation_id = window._state.conversation_id
        assert conversation_id is not None
        window._question_edit.setPlainText("总结一下")
        window._on_send_clicked()
        assert _pump(
            qapp,
            lambda: window._state.active_request_id is None
            and "第一段第二段" in window._transcript.toPlainText(),
        )
        assert len(server.requests) == 1

        log_text = (tmp_path / "diagnostics.log").read_text(encoding="utf-8")
        assert "request_started" in log_text
        assert "request_finished" in log_text
        assert "总结一下" not in log_text

        desklet.open_history()
        assert _pump(qapp, lambda: desklet._history._list.count() == 1)
        assert "总结一下" in desklet._history._list.item(0).text()

        desklet.delete_conversation(conversation_id)
        assert _pump(
            qapp, lambda: conversation_id not in desklet._worker.coordinator.conversations
        )
        # 删除可见对话后打开新的空白草稿
        assert _pump(qapp, lambda: window._state.conversation_id != conversation_id)
        assert window._state.blocks == []
        assert desklet._worker.coordinator.history() == []

        # 修改默认服务地址会生成新配置并同步默认服务，避免默认指向已禁用配置
        desklet._save_service(
            {
                "id": "mock",
                "name": "Mock 新地址",
                "base_url": server.base_url + "/v1",
                "model": "mock-model",
                "credential_index": "mock",
                "secret": "new-test-key",
            }
        )
        assert _pump(qapp, lambda: "mock-2" in desklet._services)
        assert desklet._settings.default_service_id == "mock-2"
        assert desklet._worker.coordinator.default_service_id == "mock-2"
        assert desklet._worker.provider is not None
    finally:
        desklet.quit()
    assert desklet._worker._thread is None
    assert desklet._storage.database._conn is None


def test_app_delete_generating_conversation_stops_then_deletes(
    qapp: QApplication, tmp_path, monkeypatch, server: MockOpenAIServer
) -> None:
    server.turns.append(
        MockTurn(
            chunks=[
                MockChunk(text="慢片段", delay=0.01),
                MockChunk(text="迟到", delay=5.0, finish_reason="stop"),
            ]
        )
    )
    desklet = _make_app(qapp, tmp_path / "second", monkeypatch, server)
    try:
        desklet.wake()
        window = desklet._window
        assert _pump(qapp, lambda: window._state.conversation_id is not None)
        conversation_id = window._state.conversation_id
        assert conversation_id is not None
        window._question_edit.setPlainText("慢问题")
        window._on_send_clicked()
        assert _pump(qapp, lambda: window._state.active_request_id is not None)

        desklet.delete_conversation(conversation_id)
        coordinator = desklet._worker.coordinator
        assert _pump(qapp, lambda: conversation_id not in coordinator.conversations)
        assert coordinator.is_busy is False
        assert coordinator.history() == []
        new_id = coordinator.visible_id
        assert new_id is not None and new_id != conversation_id
        assert coordinator.conversations[new_id].messages == []
    finally:
        desklet.quit()
