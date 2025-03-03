"""应用入口：组装窗口、后台线程与凭据访问。"""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from .backend import BackendWorker
from .core.credentials import CredentialStore, EnvCredentialStore
from .core.services import DEFAULT_SERVICES
from .providers.openai_compat import OpenAICompatProvider
from .ui.controller import AppController
from .ui.floating_window import FloatingWindow


def build_credential_store() -> CredentialStore:
    """Windows 用凭据管理器；其他平台退到环境变量（仅开发期）。"""
    if sys.platform == "win32":
        from .windows.credentials import WindowsCredentialStore

        return WindowsCredentialStore()
    return EnvCredentialStore()


def main() -> int:
    app = QApplication(sys.argv)
    # 按 Esc 隐藏，只有显式退出才结束应用。
    app.setQuitOnLastWindowClosed(False)

    worker = BackendWorker(
        provider=OpenAICompatProvider(),
        credentials=build_credential_store(),
        services=DEFAULT_SERVICES,
        on_event=lambda _event: None,
        default_service_id=next(iter(DEFAULT_SERVICES)),
    )
    worker.start()

    controller = AppController(worker)
    window = FloatingWindow(controller, dict(DEFAULT_SERVICES))
    window.show()
    controller.new_draft()

    exit_code = app.exec()
    worker.stop()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
