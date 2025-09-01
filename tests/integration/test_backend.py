"""后台线程测试：投递协程、跨线程事件回调与干净退出。"""

from __future__ import annotations

import asyncio
import threading
import time

from desklet.backend import BackendWorker
from desklet.core.credentials import InMemoryCredentialStore
from desklet.core.models import Conversation, MessageStatus, ServiceConfig
from desklet.providers.mock import ScriptedChunk, ScriptedProvider, ScriptedTurn
from desklet.storage.repository import SqliteStorage


def _wait_for(predicate, timeout: float = 3.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


async def _open_and_send(worker: BackendWorker) -> Conversation:
    coordinator = worker.coordinator
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "问题")
    while coordinator.is_busy:
        await asyncio.sleep(0)
    return conversation


def test_worker_runs_request_and_reports_events_from_background_thread() -> None:
    services = {
        "deepseek": ServiceConfig(
            id="deepseek",
            name="DeepSeek",
            base_url="https://api.deepseek.com/v1",
            model="deepseek-chat",
            credential_index="deepseek",
        )
    }
    events: list[object] = []
    event_threads: list[threading.Thread] = []
    provider = ScriptedProvider(
        turns=[ScriptedTurn(chunks=[ScriptedChunk(text="hi", finish_reason="stop")])]
    )

    def on_event(event: object) -> None:
        events.append(event)
        event_threads.append(threading.current_thread())

    worker = BackendWorker(
        provider=provider,
        credentials=InMemoryCredentialStore({"deepseek": "k"}),
        services=services,
        on_event=on_event,
        default_service_id="deepseek",
    )
    worker.start()
    try:
        opened: list[Conversation] = []
        worker.submit(
            _open_and_send(worker),
            done=opened.append,
        )
        assert _wait_for(lambda: bool(opened))
        conversation = opened[0]
        assert _wait_for(lambda: not worker.coordinator.is_busy)
        answer = conversation.last_assistant_message()
        assert answer is not None
        assert answer.text == "hi"
        assert all(t.name == "desklet-backend" for t in event_threads)
    finally:
        worker.stop()
    assert worker._thread is None



def test_worker_stop_cancels_active_request_and_closes_storage(tmp_path) -> None:
    services = {
        "deepseek": ServiceConfig(
            id="deepseek",
            name="DeepSeek",
            base_url="https://api.deepseek.com/v1",
            model="deepseek-chat",
            credential_index="deepseek",
        )
    }
    storage = SqliteStorage(tmp_path / "desklet.db")
    provider = ScriptedProvider(
        turns=[
            ScriptedTurn(
                chunks=[
                    ScriptedChunk(text="部分", delay=0.01),
                    ScriptedChunk(text="迟到", delay=5.0, finish_reason="stop"),
                ]
            )
        ]
    )
    worker = BackendWorker(
        provider=provider,
        credentials=InMemoryCredentialStore({"deepseek": "k"}),
        services=services,
        on_event=lambda _e: None,
        default_service_id="deepseek",
        storage=storage,
        idle_timeout=30.0,
    )
    worker.start()
    opened: list[Conversation] = []

    async def begin() -> Conversation:
        coordinator = worker.coordinator
        conversation = coordinator.open_new_draft()
        await coordinator.send(conversation.id, "问题")
        return conversation

    worker.submit(begin(), done=opened.append)
    assert _wait_for(lambda: bool(opened))
    # 等待流式首段落盘并处于生成中
    assert _wait_for(lambda: worker.coordinator.is_busy)
    time.sleep(0.05)
    worker.stop()
    assert worker._thread is None
    answer = opened[0].last_assistant_message()
    assert answer is not None
    assert answer.status is MessageStatus.STOPPED
    assert answer.text.startswith("部分")
    assert storage.database._conn is None
