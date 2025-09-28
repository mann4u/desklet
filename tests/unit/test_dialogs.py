"""界面测试：历史列表与服务设置对话框。"""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from desklet.core.models import (
    Conversation,
    Message,
    MessageStatus,
    Role,
    ServiceConfig,
)
from desklet.ui.history_dialog import HistoryDialog
from desklet.ui.service_settings_dialog import ServiceSettingsDialog


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def _fixture_secret() -> str:
    """合成测试值，不是真实密钥。"""
    return "synthetic-test-value"


def _conversation(conversation_id: str, text: str) -> Conversation:
    return Conversation(
        id=conversation_id,
        service_id="a",
        bound=True,
        messages=[
            Message(id="u1", role=Role.USER, text=text, status=MessageStatus.COMPLETED),
            Message(id="a1", role=Role.ASSISTANT, text="回答", status=MessageStatus.COMPLETED),
        ],
        created_at=1.0,
        last_sent_at=2.0,
    )


def test_history_dialog_lists_and_emits_open(qapp: QApplication) -> None:
    dialog = HistoryDialog()
    dialog.set_conversations([_conversation("c1", "第一段"), _conversation("c2", "第二段")])
    assert dialog._list.count() == 2
    dialog._list.setCurrentRow(1)
    opened: list[str] = []
    dialog.open_requested.connect(opened.append)
    dialog._on_open()
    assert opened == ["c2"]
    dialog.close()


def test_history_dialog_delete_confirm_and_busy_prompt(qapp: QApplication, monkeypatch) -> None:
    dialog = HistoryDialog()
    dialog.set_conversations([_conversation("c1", "正在生成")])
    dialog.set_busy_ids({"c1"})
    dialog._list.setCurrentRow(0)
    deleted: list[str] = []
    dialog.delete_requested.connect(deleted.append)

    calls: list[str] = []

    def fake_question(parent, title, text, buttons):
        calls.append(title)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", staticmethod(fake_question))
    dialog._on_delete()
    assert "正在生成" in calls
    assert "确认删除" in calls
    assert deleted == ["c1"]

    # 取消删除：不发出删除信号
    deleted.clear()
    calls.clear()
    monkeypatch.setattr(
        QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Cancel)
    )
    dialog._on_delete()
    assert deleted == []
    dialog.close()


def test_service_settings_dialog_loads_existing_and_new(qapp: QApplication) -> None:
    services = {
        "a": ServiceConfig(
            id="a",
            name="A",
            base_url="https://a.invalid/v1",
            model="ma",
            credential_index="ka",
        )
    }
    dialog = ServiceSettingsDialog(services, current_id="a")
    assert dialog._id_edit.text() == "a"
    assert dialog._id_edit.isEnabled() is False
    assert dialog._base_url_edit.text() == "https://a.invalid/v1"
    assert dialog._secret_edit.text() == ""

    # 切到新建
    dialog._service_combo.setCurrentIndex(dialog._service_combo.count() - 1)
    assert dialog._id_edit.isEnabled() is True
    assert dialog._id_edit.text() == ""

    payloads: list[dict] = []
    dialog.save_requested.connect(payloads.append)
    dialog._id_edit.setText("b")
    dialog._base_url_edit.setText("https://b.invalid/v1")
    dialog._model_edit.setText("mb")
    dialog._credential_edit.setText("kb")
    dialog._secret_edit.setText(_fixture_secret())
    dialog._enabled_check.setChecked(False)
    dialog._on_save()
    assert payloads[-1]["id"] == "b"
    saved = payloads[-1]
    assert saved["secret"] == _fixture_secret()
    assert saved["enabled"] is False

    tested: list[str] = []
    dialog.test_requested.connect(tested.append)
    dialog._service_combo.setCurrentIndex(0)
    dialog._on_test()
    assert tested == ["a"]
    dialog.close()


def test_set_services_refreshes_combo_preserving_selection(qapp: QApplication) -> None:
    from desklet.backend import BackendWorker
    from desklet.ui.controller import AppController
    from desklet.ui.floating_window import FloatingWindow

    from ..fixtures.fakes import InMemoryCredentialStore
    from ..fixtures.scripted_provider import ScriptedProvider

    services = {
        "a": ServiceConfig(
            id="a",
            name="A",
            base_url="https://a.invalid/v1",
            model="ma",
            credential_index="ka",
        )
    }
    worker = BackendWorker(
        provider=ScriptedProvider(),
        credentials=InMemoryCredentialStore({"ka": "k"}),
        services=services,
        on_event=lambda _e: None,
        default_service_id="a",
    )
    worker.start()
    window = FloatingWindow(AppController(worker), services)
    try:
        window.set_services(
            {
                **services,
                "b": ServiceConfig(
                    id="b",
                    name="B",
                    base_url="https://b.invalid/v1",
                    model="mb",
                    credential_index="kb",
                ),
            }
        )
        assert window._service_combo.count() == 2
        assert window._service_combo.currentData() == "a"
    finally:
        window.close()
        worker.stop()


def test_deleted_service_still_displayed_on_restored_conversation(qapp: QApplication) -> None:
    from desklet.backend import BackendWorker
    from desklet.ui.controller import AppController
    from desklet.ui.floating_window import FloatingWindow

    from ..fixtures.fakes import InMemoryCredentialStore
    from ..fixtures.scripted_provider import ScriptedProvider

    services = {
        "a": ServiceConfig(
            id="a",
            name="A",
            base_url="https://a.invalid/v1",
            model="ma",
            credential_index="ka",
        )
    }
    worker = BackendWorker(
        provider=ScriptedProvider(),
        credentials=InMemoryCredentialStore({"ka": "k"}),
        services=services,
        on_event=lambda _e: None,
        default_service_id="a",
    )
    worker.start()
    window = FloatingWindow(AppController(worker), services)
    try:
        conversation = _conversation("c1", "旧问题")
        conversation.service_id = "deleted-service"
        window._on_conversation_opened(conversation)
        assert window._service_combo.currentData() == "deleted-service"
        assert "已删除" in window._service_combo.currentText()
        assert window._service_combo.isEnabled() is False
    finally:
        window.close()
        worker.stop()


def test_escape_hides_and_emits_hidden_signal(qapp: QApplication) -> None:
    from desklet.backend import BackendWorker
    from desklet.ui.controller import AppController
    from desklet.ui.floating_window import FloatingWindow

    from ..fixtures.fakes import InMemoryCredentialStore
    from ..fixtures.scripted_provider import ScriptedProvider

    services = {
        "a": ServiceConfig(
            id="a",
            name="A",
            base_url="https://a.invalid/v1",
            model="ma",
            credential_index="ka",
        )
    }
    worker = BackendWorker(
        provider=ScriptedProvider(),
        credentials=InMemoryCredentialStore({"ka": "k"}),
        services=services,
        on_event=lambda _e: None,
        default_service_id="a",
    )
    worker.start()
    window = FloatingWindow(AppController(worker), services)
    try:
        window.show()
        seen: list[bool] = []
        window.hidden.connect(lambda: seen.append(True))
        window._hide_with_signal()
        assert window.isVisible() is False
        assert seen == [True]
    finally:
        window.close()
        worker.stop()
