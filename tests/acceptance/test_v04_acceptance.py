"""v0.4 验收：T05、T07、T08、T09 与故障恢复。

- T05 停止 A 后注入延迟片段：A 保持已停止，B 内容没有变化。
- T07 原服务不可用或密钥失效：可读历史，未自动切换目标地址。
- T08 断流后重试，或生成中强制退出：原片段标记中断，重试不重复问题。
- T09 数据库不可写或迁移失败：有明确提示，无静默丢失或覆盖。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from desklet.core.coordinator import (
    Coordinator,
    StorageWriteError,
)
from desklet.core.credentials import InMemoryCredentialStore
from desklet.core.events import CoreEvent
from desklet.core.models import (
    FailureKind,
    MessageStatus,
    ServiceConfig,
)
from desklet.providers.errors import ProviderError
from desklet.providers.mock import ScriptedChunk, ScriptedProvider, ScriptedTurn
from desklet.storage.db import Database, StorageError
from desklet.storage.repository import SqliteStorage

from ..fixtures.inputs import SYNTHETIC_DRAFT_B, SYNTHETIC_EMAIL_A


def _services() -> dict[str, ServiceConfig]:
    return {
        "a": ServiceConfig(
            id="a", name="A", base_url="https://a.invalid/v1", model="ma", credential_index="ka"
        ),
        "b": ServiceConfig(
            id="b", name="B", base_url="https://b.invalid/v1", model="mb", credential_index="kb"
        ),
    }


async def _drain(coordinator: Coordinator) -> None:
    while coordinator.is_busy:
        await asyncio.sleep(0)


def _storage(tmp_path: Path) -> SqliteStorage:
    storage = SqliteStorage(tmp_path / "desklet.db")
    storage.open()
    for service in _services().values():
        storage.upsert_service(service)
    return storage


async def test_t05_stop_a_then_late_fragment_does_not_touch_b(tmp_path) -> None:
    storage = _storage(tmp_path)
    try:
        events: list[CoreEvent] = []
        provider = ScriptedProvider(
            turns=[
                ScriptedTurn(
                    chunks=[
                        ScriptedChunk(text="A 已收", delay=0.01),
                        ScriptedChunk(text="迟到片段", delay=5.0, finish_reason="stop"),
                    ]
                )
            ]
        )
        coordinator = Coordinator(
            provider=provider,
            credentials=InMemoryCredentialStore({"ka": "key-a", "kb": "key-b"}),
            services=_services(),
            emit=events.append,
            default_service_id="a",
            storage=storage,
        )
        conversation_a = coordinator.open_new_draft()
        request_id = await coordinator.send(
            conversation_a.id, "总结 A", context=SYNTHETIC_EMAIL_A
        )
        await asyncio.sleep(0.05)
        assert await coordinator.stop() is True
        answer_a = conversation_a.last_assistant_message()
        assert answer_a is not None
        assert answer_a.status is MessageStatus.STOPPED
        assert answer_a.text == "A 已收"

        # 打开 B 并注入延迟片段
        conversation_b = coordinator.open_new_draft()
        conversation_b.draft_text = SYNTHETIC_DRAFT_B
        assert coordinator._handle_delta(request_id, "迟到片段") is False
        assert answer_a.text == "A 已收"
        assert answer_a.status is MessageStatus.STOPPED
        assert conversation_b.messages == []
        assert conversation_b.draft_text == SYNTHETIC_DRAFT_B
        assert len(provider.calls) == 1
    finally:
        storage.close()


async def test_t07_service_unavailable_keeps_history_and_no_redirect(tmp_path) -> None:
    path = tmp_path / "desklet.db"
    storage = _storage(tmp_path)
    provider = ScriptedProvider(
        turns=[ScriptedTurn(chunks=[ScriptedChunk(text="A 的回答", finish_reason="stop")])]
    )
    coordinator = Coordinator(
        provider=provider,
        credentials=InMemoryCredentialStore({"ka": "key-a", "kb": "key-b"}),
        services=_services(),
        emit=lambda _e: None,
        default_service_id="a",
        storage=storage,
    )
    conversation_a = coordinator.open_new_draft()
    await coordinator.send(conversation_a.id, "总结 A", context=SYNTHETIC_EMAIL_A)
    await _drain(coordinator)
    storage.close()

    # 重启后 A 的密钥失效
    restarted_storage = SqliteStorage(path)
    restarted_storage.open()
    try:
        restarted_provider = ScriptedProvider(
            turns=[ScriptedTurn(error=ProviderError(FailureKind.AUTH, "鉴权失败：请检查服务密钥"))]
        )
        restarted = Coordinator(
            provider=restarted_provider,
            credentials=InMemoryCredentialStore({"kb": "key-b"}),  # 没有 A 的凭据
            services=_services(),
            emit=lambda _e: None,
            default_service_id="a",
            storage=restarted_storage,
        )
        # 可读历史，无需联网
        loaded = restarted_storage.load_conversation(conversation_a.id)
        assert loaded is not None
        assert loaded.messages[-1].text == "A 的回答"
        assert restarted.conversations[conversation_a.id].bound is True
        assert restarted.conversations[conversation_a.id].service_id == "a"
        # 未自动切换目标地址，未发出请求
        from desklet.core.coordinator import CredentialUnavailableError

        with pytest.raises(CredentialUnavailableError):
            await restarted.send(conversation_a.id, "继续 A")
        assert restarted_provider.calls == []
        # 默认服务改成 b 也不改变已绑定对话的目标
        restarted.set_default_service("b")
        assert restarted.conversations[conversation_a.id].service_id == "a"
        with pytest.raises(CredentialUnavailableError):
            await restarted.send(conversation_a.id, "再次继续 A")
        assert restarted_provider.calls == []
    finally:
        restarted_storage.close()


async def test_t08_stream_break_marks_interrupted_and_retry_does_not_duplicate(
    tmp_path,
) -> None:
    storage = _storage(tmp_path)
    try:
        provider = ScriptedProvider(
            turns=[
                ScriptedTurn(
                    chunks=[
                        ScriptedChunk(text="半段", delay=0.01),
                        ScriptedChunk(text="", delay=0.0, finish_reason=None),
                    ],
                    error=None,
                    omit_end=True,
                ),
                ScriptedTurn(chunks=[ScriptedChunk(text="重试完整", finish_reason="stop")]),
            ]
        )
        events: list[CoreEvent] = []
        coordinator = Coordinator(
            provider=provider,
            credentials=InMemoryCredentialStore({"ka": "key-a"}),
            services=_services(),
            emit=events.append,
            default_service_id="a",
            storage=storage,
        )
        conversation = coordinator.open_new_draft()
        await coordinator.send(conversation.id, "问题")
        await _drain(coordinator)
        answer = conversation.last_assistant_message()
        assert answer is not None
        assert answer.status is MessageStatus.INTERRUPTED
        assert answer.text == "半段"
        assert answer.can_retry is True

        await coordinator.retry(conversation.id)
        await _drain(coordinator)
        retried = conversation.last_assistant_message()
        assert retried is not None
        assert retried.text == "重试完整"
        # 重试不重复问题：用户消息只有一条，重试请求的 messages 里问题只出现一次
        user_messages = [m for m in conversation.messages if m.role.value == "user"]
        assert len(user_messages) == 1
        retry_messages = provider.calls[1]["messages"]
        assert isinstance(retry_messages, list)
        assert sum(1 for m in retry_messages if m["content"] == "问题") == 1
        # 原片段保留，重试新增回答，不拼接旧半段
        assert conversation.messages[-2].text == "半段"
        assert conversation.messages[-1].text == "重试完整"
    finally:
        storage.close()


async def test_t08_forced_exit_during_generation_recovers_interrupted(tmp_path) -> None:
    path = tmp_path / "desklet.db"
    storage = _storage(tmp_path)
    provider = ScriptedProvider(
        turns=[
            ScriptedTurn(
                chunks=[
                    ScriptedChunk(text="已收片段", delay=0.01),
                    ScriptedChunk(text="未到", delay=5.0, finish_reason="stop"),
                ]
            )
        ]
    )
    coordinator = Coordinator(
        provider=provider,
        credentials=InMemoryCredentialStore({"ka": "key-a"}),
        services=_services(),
        emit=lambda _e: None,
        default_service_id="a",
        storage=storage,
        flush_chars=1,
    )
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "问题")
    await asyncio.sleep(0.05)
    storage.close()  # 强制退出：不写终态

    restarted_storage = SqliteStorage(path)
    restarted_storage.open()
    try:
        restarted = Coordinator(
            provider=ScriptedProvider(),
            credentials=InMemoryCredentialStore({"ka": "key-a"}),
            services=_services(),
            emit=lambda _e: None,
            default_service_id="a",
            storage=restarted_storage,
        )
        recovered = restarted.conversations[conversation.id]
        answer = recovered.last_assistant_message()
        assert answer is not None
        assert answer.status is MessageStatus.INTERRUPTED
        assert answer.failure_kind is FailureKind.CONNECTION
        assert answer.text == "已收片段"
        assert answer.can_retry is True
    finally:
        restarted_storage.close()


async def test_t09_database_unwritable_reports_and_keeps_data(tmp_path) -> None:
    from desklet.core.storage import InMemoryRepository

    repo = InMemoryRepository()
    provider = ScriptedProvider(
        turns=[ScriptedTurn(chunks=[ScriptedChunk(text="回答", finish_reason="stop")])]
    )
    coordinator = Coordinator(
        provider=provider,
        credentials=InMemoryCredentialStore({"ka": "key-a"}),
        services=_services(),
        emit=lambda _e: None,
        default_service_id="a",
        storage=repo,
    )
    conversation = coordinator.open_new_draft()
    repo.fail_writes = True
    with pytest.raises(StorageWriteError):
        await coordinator.send(conversation.id, "问题")
    assert conversation.draft_text == ""
    assert conversation.messages == []
    assert provider.calls == []
    assert coordinator.save_error is not None
    assert "失败" in coordinator.save_error


async def test_t09_migration_failure_preserves_original_file(tmp_path) -> None:
    path = tmp_path / "desklet.db"
    storage = _storage(tmp_path)
    storage.upsert_service(_services()["a"])
    storage.close()

    # 构造一个版本号合法但结构损坏的数据库：版本表指向 2（高于程序支持）
    import sqlite3

    conn = sqlite3.connect(str(path))
    conn.execute("UPDATE meta SET value='99' WHERE key='schema_version'")
    conn.commit()
    conn.close()
    original_bytes = path.read_bytes()

    db = Database(path)
    with pytest.raises(StorageError):
        db.open()
    assert path.read_bytes() == original_bytes  # 原文件保留，不被空库覆盖


async def test_save_failure_marks_final_message_unsaved(tmp_path) -> None:
    from desklet.core.storage import InMemoryRepository

    repo = InMemoryRepository()
    provider = ScriptedProvider(
        turns=[
            ScriptedTurn(
                chunks=[
                    ScriptedChunk(text="部分", delay=0.01),
                    ScriptedChunk(text="完成", delay=0.02, finish_reason="stop"),
                ]
            )
        ]
    )
    events: list[CoreEvent] = []
    coordinator = Coordinator(
        provider=provider,
        credentials=InMemoryCredentialStore({"ka": "key-a"}),
        services=_services(),
        emit=events.append,
        default_service_id="a",
        storage=repo,
        flush_chars=1,
    )
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "问题")
    repo.fail_writes = True
    await _drain(coordinator)
    finished = [e for e in events if isinstance(e, CoreEvent) and type(e).__name__ == "RequestFinished"]
    assert finished
    assert getattr(finished[-1], "save_failed", False) is True
    assert coordinator.save_error is not None


async def test_stop_and_finish_race_accepts_only_one_terminal_state(tmp_path) -> None:
    storage = _storage(tmp_path)
    try:
        provider = ScriptedProvider(
            turns=[
                ScriptedTurn(
                    chunks=[ScriptedChunk(text="完成", delay=0.0, finish_reason="stop")]
                )
            ]
        )
        events: list[CoreEvent] = []
        coordinator = Coordinator(
            provider=provider,
            credentials=InMemoryCredentialStore({"ka": "key-a"}),
            services=_services(),
            emit=events.append,
            default_service_id="a",
            storage=storage,
        )
        conversation = coordinator.open_new_draft()
        await coordinator.send(conversation.id, "问题")
        # 同时触发停止与自然完成
        await asyncio.gather(coordinator.stop(), asyncio.sleep(0))
        await _drain(coordinator)
        from desklet.core.events import RequestFinished

        finished = [e for e in events if isinstance(e, RequestFinished)]
        assert len(finished) == 1
        answer = conversation.last_assistant_message()
        assert answer is not None
        assert answer.status in (MessageStatus.COMPLETED, MessageStatus.STOPPED)
    finally:
        storage.close()
