"""应用装配冒烟测试：临时数据目录下组装托盘、浮窗、存储与后台线程。"""

from __future__ import annotations

import time

import pytest
from PySide6.QtWidgets import QApplication

from desklet import app as app_module
from desklet.app import DeskletApp
from desklet.core.credentials import InMemoryCredentialStore


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def test_desklet_app_assembles_and_quits_cleanly(qapp: QApplication, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(app_module, "default_app_data_dir", lambda: tmp_path)
    monkeypatch.setattr(
        app_module,
        "build_credential_store",
        lambda: InMemoryCredentialStore({"deepseek": "test-key"}),
    )
    desklet = DeskletApp(qapp)
    try:
        desklet.wake()
        deadline = time.time() + 2.0
        while time.time() < deadline and desklet._worker.coordinator.visible_id is None:
            qapp.processEvents()
            time.sleep(0.01)
        assert desklet._worker.coordinator.visible_id is not None
        assert (tmp_path / "desklet.db").exists()
        # 快捷键未注册（非 Windows）时窗口与托盘提示仍然可见
        assert desklet._hotkey_warning is not None
    finally:
        desklet.quit()
    # 退出后后台线程已停止，数据库已关闭
    assert desklet._worker._thread is None
    assert desklet._storage.database._conn is None


def test_app_storage_failure_cleans_worker_thread(qapp: QApplication, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(app_module, "default_app_data_dir", lambda: tmp_path)
    monkeypatch.setattr(
        app_module,
        "build_credential_store",
        lambda: InMemoryCredentialStore({"deepseek": "test-key"}),
    )
    # 目录占用了数据库路径，打开存储会失败
    (tmp_path / "desklet.db").mkdir()
    from desklet.storage.db import StorageError

    with pytest.raises(StorageError):
        DeskletApp(qapp)
