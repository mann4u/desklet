"""界面到后台线程的桥接：把动作投递到 asyncio 循环，并把结果转成 Qt 信号。"""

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
    history_loaded = Signal(object, object)
    notification = Signal(str, str)
    service_tested = Signal(bool, object)
    services_updated = Signal(object, object, object)

    def __init__(self, worker: BackendWorker, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._worker = worker
        # 后台线程调用 on_event；保留既有监听（如诊断日志）并转成 Qt 信号。
        previous = worker.on_event

        def forward(event: CoreEvent) -> None:
            previous(event)
            self._on_core_event(event)

        worker.on_event = forward

    def _on_core_event(self, event: CoreEvent) -> None:
        self.core_event.emit(event)

    def _fail(self, action: str, exc: BaseException) -> None:
        self.action_failed.emit(action, str(exc))

    def _fail_notify(self, title: str, exc: BaseException) -> None:
        self.notification.emit(title, str(exc))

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

    def load_history(self) -> None:
        async def action() -> tuple[Any, Any]:
            coordinator = self._worker.coordinator
            return coordinator.history(), coordinator.active_conversation_id

        def done(result: tuple[Any, Any]) -> None:
            self.history_loaded.emit(result[0], result[1])

        self._worker.submit(
            action(),
            done=done,
            error=lambda exc: self._fail("load_history", exc),
        )

    def delete_conversation(self, conversation_id: str) -> None:
        async def action() -> tuple[Any, Any, Any]:
            coordinator = self._worker.coordinator
            if coordinator.active_conversation_id == conversation_id:
                await coordinator.stop()
            deleted = await coordinator.delete_conversation(conversation_id)
            opened = None
            if deleted and coordinator.visible_id is None:
                opened = coordinator.restore_recent()
            return opened, coordinator.history(), coordinator.active_conversation_id

        def done(result: tuple[Any, Any, Any]) -> None:
            opened, history, active_id = result
            if opened is not None:
                self.conversation_opened.emit(opened)
            self.history_loaded.emit(history, active_id)

        self._worker.submit(
            action(),
            done=done,
            error=lambda exc: self._fail_notify("Desklet 删除失败", exc),
        )

    def set_default_service(self, service_id: str | None) -> None:
        async def action() -> None:
            self._worker.coordinator.set_default_service(service_id)

        self._worker.submit(
            action(),
            error=lambda exc: self._fail("set_default_service", exc),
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
