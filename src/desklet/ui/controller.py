"""界面到后台线程的桥接：把动作投递到 asyncio 循环，并把核心事件转成 Qt 信号。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, Signal

from ..backend import BackendWorker
from ..core.events import CoreEvent


class AppController(QObject):
    """所有核心层动作都经此进入后台循环；结果以信号回到界面线程。"""

    core_event = Signal(object)
    action_failed = Signal(str, str)
    conversation_opened = Signal(object)

    def __init__(self, worker: BackendWorker, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._worker = worker
        # 后台线程调用 on_event；Qt 信号跨线程自动排队到界面线程。
        worker.on_event = self._on_core_event

    def _on_core_event(self, event: CoreEvent) -> None:
        self.core_event.emit(event)

    def _fail(self, action: str, exc: BaseException) -> None:
        self.action_failed.emit(action, str(exc))

    def new_draft(self) -> None:
        async def action() -> Any:
            return self._worker.coordinator.open_new_draft()

        self._worker.submit(
            action(),
            done=self.conversation_opened.emit,
            error=lambda exc: self._fail("new_draft", exc),
        )

    def restore_recent(self) -> None:
        async def action() -> Any:
            return self._worker.coordinator.restore_recent()

        self._worker.submit(
            action(),
            done=self.conversation_opened.emit,
            error=lambda exc: self._fail("restore_recent", exc),
        )

    def open_conversation(self, conversation_id: str) -> None:
        async def action() -> Any:
            return self._worker.coordinator.open_conversation(conversation_id)

        self._worker.submit(
            action(),
            done=self.conversation_opened.emit,
            error=lambda exc: self._fail("open_conversation", exc),
        )

    def delete_conversation(self, conversation_id: str) -> None:
        async def action() -> bool:
            return await self._worker.coordinator.delete_conversation(conversation_id)

        self._worker.submit(
            action(),
            error=lambda exc: self._fail("delete_conversation", exc),
        )

    def set_draft(
        self,
        conversation_id: str,
        *,
        text: str | None = None,
        context: str | None = None,
    ) -> None:
        async def action() -> None:
            self._worker.coordinator.set_draft(
                conversation_id, text=text, context=context
            )

        self._worker.submit(action(), error=lambda exc: self._fail("set_draft", exc))

    def send(
        self,
        conversation_id: str,
        question: str,
        *,
        context: str = "",
        service_id: str | None = None,
    ) -> None:
        async def action() -> str:
            return await self._worker.coordinator.send(
                conversation_id,
                question,
                context=context,
                service_id=service_id,
            )

        self._worker.submit(
            action(),
            error=lambda exc: self._fail("send", exc),
        )

    def stop(self) -> None:
        async def action() -> bool:
            return await self._worker.coordinator.stop()

        self._worker.submit(
            action(),
            error=lambda exc: self._fail("stop", exc),
        )

    def retry(self, conversation_id: str, message_id: str | None = None) -> None:
        async def action() -> str:
            return await self._worker.coordinator.retry(conversation_id, message_id)

        self._worker.submit(
            action(),
            error=lambda exc: self._fail("retry", exc),
        )
