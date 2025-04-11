"""后台线程：运行 asyncio 事件循环，并持有协调器与唯一活动请求。"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Coroutine, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, TypeVar

from .core.coordinator import Coordinator, CoordinatorError
from .core.credentials import CredentialStore
from .core.events import CoreEvent
from .core.models import ServiceConfig
from .core.storage import Repository
from .providers.base import Provider

T = TypeVar("T")


@dataclass
class _Pending:
    coro: Coroutine[Any, Any, Any]
    done: Callable[[Any], None] | None = None
    error: Callable[[BaseException], None] | None = None


@dataclass
class BackendWorker:
    """在独立线程里跑 asyncio 循环。

    界面线程通过 ``submit`` 投递协程；核心事件通过 ``on_event`` 回调回到界面
    （由界面自行转成 Qt 跨线程信号）。
    """

    provider: Provider
    credentials: CredentialStore
    services: Mapping[str, ServiceConfig]
    on_event: Callable[[CoreEvent], None]
    default_service_id: str | None = None
    storage: Repository | None = None
    idle_timeout: float | None = None
    coordinator: Coordinator = field(init=False)
    _loop: asyncio.AbstractEventLoop | None = field(default=None, init=False)
    _thread: threading.Thread | None = field(default=None, init=False)
    _ready: threading.Event = field(default_factory=threading.Event, init=False)
    _pending: list[_Pending] = field(default_factory=list, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def __post_init__(self) -> None:
        self.coordinator = Coordinator(
            provider=self.provider,
            credentials=self.credentials,
            services=self.services,
            emit=self._emit_from_loop,
            default_service_id=self.default_service_id,
            storage=self.storage,
            idle_timeout=self.idle_timeout,
        )

    def _emit_from_loop(self, event: CoreEvent) -> None:
        self.on_event(event)

    # ---------------------------------------------------------------- 生命周期

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._thread_main, name="desklet-backend", daemon=True
        )
        self._thread.start()
        self._ready.wait(timeout=5.0)

    def stop(self, timeout: float = 5.0) -> None:
        loop = self._loop
        thread = self._thread
        if loop is None or thread is None:
            return
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=timeout)
        self._thread = None
        self._loop = None
        self._ready.clear()

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            with self._lock:
                pending = list(self._pending)
                self._pending.clear()
            for item in pending:
                item.coro.close()
            with suppress(Exception):
                loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    # ---------------------------------------------------------------- 投递

    def submit(
        self,
        coro: Coroutine[Any, Any, T],
        *,
        done: Callable[[T], None] | None = None,
        error: Callable[[BaseException], None] | None = None,
    ) -> None:
        """把协程投递到后台循环；结果回调在后台线程触发。"""
        loop = self._loop
        if loop is None or loop.is_closed():
            coro.close()
            raise RuntimeError("后台线程尚未启动")
        item = _Pending(coro=coro, done=done, error=error)  # type: ignore[arg-type]
        loop.call_soon_threadsafe(self._run_pending, item)

    def _run_pending(self, item: _Pending) -> None:
        async def runner() -> None:
            try:
                result = await item.coro
            except CoordinatorError as exc:
                if item.error is not None:
                    item.error(exc)
            except asyncio.CancelledError:
                raise
            except BaseException as exc:  # noqa: BLE001 - 统一回传界面
                if item.error is not None:
                    item.error(exc)
            else:
                if item.done is not None:
                    item.done(result)

        asyncio.ensure_future(runner(), loop=self._loop)
