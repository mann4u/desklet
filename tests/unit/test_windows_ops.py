"""v0.2 测试：快捷键解析、设置存储、单实例、托盘与窗口行为。"""

from __future__ import annotations

import time

import pytest
from PySide6.QtWidgets import QApplication

from desklet.core.settings import AppSettings
from desklet.storage.settings_store import SettingsStore
from desklet.ui.settings_dialog import SettingsDialog
from desklet.ui.tray import TrayController
from desklet.windows.hotkey import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_SHIFT,
    HotkeyFormatError,
    HotkeyResult,
    NullHotkeyBackend,
    format_hotkey,
    parse_hotkey,
)
from desklet.windows.single_instance import (
    acquire_single_instance,
    release_single_instance,
)


def test_parse_hotkey_common_forms() -> None:
    assert parse_hotkey("Ctrl+Alt+Space") == (MOD_CONTROL | MOD_ALT, 0x20)
    assert parse_hotkey("ctrl+shift+a") == (MOD_CONTROL | MOD_SHIFT, ord("A"))
    assert parse_hotkey("Alt+F4") == (MOD_ALT, 0x73)
    assert format_hotkey("ctrl+alt+space") == "Ctrl+Alt+Space"
    assert format_hotkey("ctrl+shift+a") == "Ctrl+Shift+A"


@pytest.mark.parametrize("spec", ["", "Ctrl+Alt", "Ctrl+Alt+A+B", "Ctrl+Alt+??"])
def test_parse_hotkey_rejects_invalid(spec: str) -> None:
    with pytest.raises(HotkeyFormatError):
        parse_hotkey(spec)


def test_null_backend_reports_conflict_reason() -> None:
    backend = NullHotkeyBackend()
    result = backend.register("Ctrl+Alt+Space", lambda: None)
    assert result.registered is False
    assert result.reason
    assert result.spec == "Ctrl+Alt+Space"


def test_settings_store_round_trip_and_corrupt_file(tmp_path) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    assert store.load().hotkey == AppSettings().hotkey
    settings = AppSettings(default_service_id="other", hotkey="Ctrl+Shift+Space")
    assert store.save(settings) is True
    loaded = store.load()
    assert loaded.default_service_id == "other"
    assert loaded.hotkey == "Ctrl+Shift+Space"

    store.path.write_text("{not json", encoding="utf-8")
    fallback = store.load()
    assert fallback.default_service_id is None
    assert store.path.exists()  # 损坏文件保留，不静默覆盖


def test_settings_store_handles_bad_version(tmp_path) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    store.path.write_text('{"config_version": "oops"}', encoding="utf-8")
    assert store.load().config_version == 1


def test_single_instance_lock() -> None:
    release_single_instance()
    assert acquire_single_instance("Desklet.Test.SingleInstance") is True
    assert acquire_single_instance("Desklet.Test.SingleInstance") is False
    release_single_instance()


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def _pump(qapp: QApplication, predicate, timeout: float = 2.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        qapp.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    qapp.processEvents()
    return predicate()


def test_tray_actions_emit_signals(qapp: QApplication) -> None:
    tray = TrayController()
    seen: list[str] = []
    tray.wake_requested.connect(lambda: seen.append("wake"))
    tray.restore_requested.connect(lambda: seen.append("restore"))
    tray.settings_requested.connect(lambda: seen.append("settings"))
    tray.service_settings_requested.connect(lambda: seen.append("service_settings"))
    tray.quit_requested.connect(lambda: seen.append("quit"))
    tray._wake_action.trigger()
    tray._restore_action.trigger()
    tray._settings_action.trigger()
    tray._service_settings_action.trigger()
    tray._quit_action.trigger()
    qapp.processEvents()
    assert seen == ["wake", "restore", "settings", "service_settings", "quit"]


def test_settings_dialog_shows_hotkey_warning_and_values(qapp: QApplication) -> None:
    from desklet.core.models import ServiceConfig

    services = {
        "deepseek": ServiceConfig(
            id="deepseek",
            name="DeepSeek",
            base_url="https://api.deepseek.com/v1",
            model="deepseek-chat",
            credential_index="deepseek",
        ),
        "other": ServiceConfig(
            id="other",
            name="Other",
            base_url="https://example.invalid/v1",
            model="other",
            credential_index="other",
        ),
    }
    dialog = SettingsDialog(
        hotkey="Ctrl+Alt+Space",
        hotkey_warning="快捷键已被占用",
        default_service_id="other",
        services=services,
    )
    assert dialog.hotkey == "Ctrl+Alt+Space"
    assert dialog.default_service_id == "other"
    assert dialog._warning_label.text() == "快捷键已被占用"
    assert dialog._warning_label.isVisibleTo(dialog) is True
    dialog.set_warning(None)
    assert dialog._warning_label.isVisibleTo(dialog) is False
    dialog.close()


def test_floating_window_shows_hotkey_warning(qapp: QApplication) -> None:
    from desklet.backend import BackendWorker
    from desklet.core.models import ServiceConfig
    from desklet.ui.controller import AppController
    from desklet.ui.floating_window import FloatingWindow

    from ..fixtures.fakes import InMemoryCredentialStore
    from ..fixtures.scripted_provider import ScriptedProvider

    services = {
        "deepseek": ServiceConfig(
            id="deepseek",
            name="DeepSeek",
            base_url="https://api.deepseek.com/v1",
            model="deepseek-chat",
            credential_index="deepseek",
        )
    }
    worker = BackendWorker(
        provider=ScriptedProvider(),
        credentials=InMemoryCredentialStore({"deepseek": "k"}),
        services=services,
        on_event=lambda _e: None,
        default_service_id="deepseek",
    )
    worker.start()
    window = FloatingWindow(AppController(worker), services)
    try:
        window.set_hotkey_warning("快捷键已被占用")
        assert window._hotkey_label.text() == "快捷键已被占用"
        assert window._hotkey_label.isVisibleTo(window) is True
        window.set_hotkey_warning(None)
        assert window._hotkey_label.isVisibleTo(window) is False
    finally:
        window.close()
        worker.stop()


def test_hotkey_result_has_reason_when_unregistered() -> None:
    result = HotkeyResult(False, "Ctrl+Alt+Space", "被占用")
    assert result.registered is False
    assert result.reason == "被占用"
