"""v0.3 验收：T04、T06、T11、T12、T13 与双服务隔离。

- T04 A 完成后发出 B：B 请求不含 A 内容，A 回答完整。
- T06 切到 B、重启、恢复 A：追问仍由 A 接收，未携带新剪贴板。
- T11 跨月启动，删除最近一段对话后重启：未删除的旧记录仍在，快捷恢复打开最近保留的对话。
- T12 删除最后一段对话，重启并快捷恢复：显示空白草稿，无残留，服务配置仍可用。
- T13 对正在生成的对话取消删除，再停止并确认删除：取消时继续生成，删除成功后迟到的片段不能恢复对话。
"""

from __future__ import annotations

import asyncio

import pytest

from desklet.core.coordinator import (
    ConversationBusyError,
    Coordinator,
    CredentialUnavailableError,
)
from desklet.core.credentials import InMemoryCredentialStore
from desklet.core.events import CoreEvent
from desklet.core.models import MessageStatus, ServiceConfig
from desklet.providers.mock import ScriptedChunk, ScriptedProvider, ScriptedTurn
from desklet.storage.repository import SqliteStorage

from ..fixtures.inputs import SYNTHETIC_DRAFT_B, SYNTHETIC_EMAIL_A


def _two_services() -> dict[str, ServiceConfig]:
    return {
        "service-a": ServiceConfig(
            id="service-a",
            name="Service A",
            base_url="https://a.invalid/v1",
            model="model-a",
            credential_index="cred-a",
        ),
        "service-b": ServiceConfig(
            id="service-b",
            name="Service B",
            base_url="https://b.invalid/v1",
            model="model-b",
            credential_index="cred-b",
        ),
    }


def _secrets() -> dict[str, str]:
    return {"cred-a": "key-a", "cred-b": "key-b"}


async def _drain(coordinator: Coordinator) -> None:
    while coordinator.is_busy:
        await asyncio.sleep(0)


def _open_storage(tmp_path, name: str = "desklet.db") -> SqliteStorage:
    storage = SqliteStorage(tmp_path / name)
    storage.open()
    for service in _two_services().values():
        storage.upsert_service(service)
    return storage


def _coordinator(
    storage: SqliteStorage,
    provider: ScriptedProvider,
    events: list[CoreEvent],
    *,
    clock=None,
    secrets: dict[str, str] | None = None,
) -> Coordinator:
    return Coordinator(
        provider=provider,
        credentials=InMemoryCredentialStore(secrets or _secrets()),
        services=_two_services(),
        emit=events.append,
        default_service_id="service-a",
        storage=storage,
        clock=clock or (lambda: 1000.0),
    )


async def test_t04_completed_a_then_b_does_not_leak_a_content(tmp_path) -> None:
    storage = _open_storage(tmp_path)
    try:
        events: list[CoreEvent] = []
        provider = ScriptedProvider(
            turns=[
                ScriptedTurn(
                    chunks=[
                        ScriptedChunk(text="A 的回答", finish_reason="stop"),
                    ]
                ),
                ScriptedTurn(chunks=[ScriptedChunk(text="B 的回答", finish_reason="stop")]),
            ]
        )
        coordinator = _coordinator(storage, provider, events)
        conversation_a = coordinator.open_new_draft()
        await coordinator.send(
            conversation_a.id, "总结邮件 A", context=SYNTHETIC_EMAIL_A
        )
        await _drain(coordinator)

        conversation_b = coordinator.open_new_draft()
        await coordinator.send(
            conversation_b.id,
            SYNTHETIC_DRAFT_B,
            context=SYNTHETIC_DRAFT_B,
            service_id="service-b",
        )
        await _drain(coordinator)

        assert len(provider.calls) == 2
        first_messages = provider.calls[0]["messages"]
        second_messages = provider.calls[1]["messages"]
        assert isinstance(first_messages, list)
        assert isinstance(second_messages, list)
        joined_b = "\n".join(str(item["content"]) for item in second_messages)
        assert SYNTHETIC_EMAIL_A not in joined_b
        assert "A 的回答" not in joined_b
        assert provider.calls[1]["service_id"] == "service-b"
        assert provider.calls[1]["api_key"] == "key-b"
        answer_a = conversation_a.last_assistant_message()
        assert answer_a is not None
        assert answer_a.text == "A 的回答"
        assert answer_a.status is MessageStatus.COMPLETED
    finally:
        storage.close()


async def test_t06_switch_to_b_restart_restore_a_and_follow_up(tmp_path) -> None:
    path = tmp_path / "desklet.db"
    storage = _open_storage(tmp_path)
    provider = ScriptedProvider(
        turns=[ScriptedTurn(chunks=[ScriptedChunk(text="A 的回答", finish_reason="stop")])]
    )
    coordinator = _coordinator(storage, provider, [])
    conversation_a = coordinator.open_new_draft()
    await coordinator.send(conversation_a.id, "总结邮件 A", context=SYNTHETIC_EMAIL_A)
    await _drain(coordinator)
    # 切到 B（新草稿）
    conversation_b = coordinator.open_new_draft()
    conversation_b.draft_text = SYNTHETIC_DRAFT_B
    storage.close()  # 模拟退出

    restarted_storage = SqliteStorage(path)
    restarted_storage.open()
    try:
        restarted_provider = ScriptedProvider(
            turns=[ScriptedTurn(chunks=[ScriptedChunk(text="A 的追问回答", finish_reason="stop")])]
        )
        restarted = _coordinator(restarted_storage, restarted_provider, [])
        restored = restarted.restore_recent()
        assert restored.id == conversation_a.id
        await restarted.send(restored.id, "继续追问 A")
        await _drain(restarted)

        assert len(restarted_provider.calls) == 1
        call = restarted_provider.calls[0]
        assert call["service_id"] == "service-a"
        assert call["base_url"] == "https://a.invalid/v1"
        assert call["api_key"] == "key-a"
        messages = call["messages"]
        assert isinstance(messages, list)
        joined = "\n".join(str(item["content"]) for item in messages)
        # 未携带新剪贴板（B 的草稿）内容
        assert SYNTHETIC_DRAFT_B not in joined
        assert messages[-1]["content"] == "继续追问 A"
        # 原对话内容仍在
        assert "总结邮件 A" in joined
        assert "A 的回答" in joined
    finally:
        restarted_storage.close()


async def test_t11_cross_month_and_delete_recent_then_restart(tmp_path) -> None:
    path = tmp_path / "desklet.db"
    storage = _open_storage(tmp_path)
    now = [2_000_000.0]
    provider = ScriptedProvider(
        turns=[
            ScriptedTurn(chunks=[ScriptedChunk(text="旧回答", finish_reason="stop")]),
            ScriptedTurn(chunks=[ScriptedChunk(text="新回答", finish_reason="stop")]),
        ]
    )
    coordinator = _coordinator(storage, provider, [], clock=lambda: now[0])
    old = coordinator.open_new_draft()
    await coordinator.send(old.id, "旧问题")
    await _drain(coordinator)
    now[0] += 2_592_000.0  # 30 天后（跨月）
    recent = coordinator.open_new_draft()
    await coordinator.send(recent.id, "新问题")
    await _drain(coordinator)
    assert coordinator.restore_recent().id == recent.id

    assert await coordinator.delete_conversation(recent.id) is True
    storage.close()

    restarted_storage = SqliteStorage(path)
    restarted_storage.open()
    try:
        restarted = _coordinator(restarted_storage, ScriptedProvider(), [])
        # 未删除的旧记录仍在
        loaded_old = restarted_storage.load_conversation(old.id)
        assert loaded_old is not None
        assert loaded_old.messages[-1].text == "旧回答"
        # 快捷恢复打开最近保留的对话
        assert restarted.restore_recent().id == old.id
    finally:
        restarted_storage.close()


async def test_t12_delete_last_conversation_then_restart_blank_draft(tmp_path) -> None:
    path = tmp_path / "desklet.db"
    storage = _open_storage(tmp_path)
    provider = ScriptedProvider(
        turns=[ScriptedTurn(chunks=[ScriptedChunk(text="回答", finish_reason="stop")])]
    )
    coordinator = _coordinator(storage, provider, [])
    only = coordinator.open_new_draft()
    await coordinator.send(only.id, "唯一问题")
    await _drain(coordinator)
    assert await coordinator.delete_conversation(only.id) is True
    storage.close()

    restarted_storage = SqliteStorage(path)
    restarted_storage.open()
    try:
        restarted = _coordinator(restarted_storage, ScriptedProvider(), [])
        blank = restarted.restore_recent()
        assert blank.messages == []
        assert blank.id != only.id
        assert restarted_storage.list_conversations() == []
        # 消息和生成记录没有残留
        conn = restarted_storage.database.connection
        assert conn.execute("SELECT COUNT(*) AS n FROM messages").fetchone()["n"] == 0
        assert conn.execute("SELECT COUNT(*) AS n FROM attempts").fetchone()["n"] == 0
        # 服务配置仍可用
        assert set(restarted_storage.list_services()) == {"service-a", "service-b"}
    finally:
        restarted_storage.close()


async def test_t13_cancel_delete_keeps_generating_then_stop_and_delete(tmp_path) -> None:
    storage = _open_storage(tmp_path)
    try:
        provider = ScriptedProvider(
            turns=[
                ScriptedTurn(
                    chunks=[
                        ScriptedChunk(text="片段一", delay=0.01),
                        ScriptedChunk(text="片段二", delay=0.05),
                        ScriptedChunk(text="迟到片段", delay=5.0, finish_reason="stop"),
                    ]
                )
            ]
        )
        coordinator = _coordinator(storage, provider, [])
        conversation = coordinator.open_new_draft()
        await coordinator.send(conversation.id, "问题")
        await asyncio.sleep(0.05)

        # 取消删除：不影响当前请求
        with pytest.raises(ConversationBusyError):
            await coordinator.delete_conversation(conversation.id)
        assert coordinator.is_busy is True
        await asyncio.sleep(0.1)
        assert conversation.last_assistant_message() is not None
        assert "片段" in conversation.last_assistant_message().text  # type: ignore[union-attr]

        # 停止并确认删除
        await coordinator.stop()
        assert await coordinator.delete_conversation(conversation.id) is True
        assert storage.load_conversation(conversation.id) is None
        # 删除成功后迟到的片段不能恢复对话
        assert coordinator._handle_delta("any-request", "迟到片段") is False
        assert storage.load_conversation(conversation.id) is None
        assert coordinator.conversations.get(conversation.id) is None
    finally:
        storage.close()


async def test_dual_service_isolation_with_missing_a_credential(tmp_path) -> None:
    storage = _open_storage(tmp_path)
    try:
        provider = ScriptedProvider(
            turns=[
                ScriptedTurn(chunks=[ScriptedChunk(text="A 回答", finish_reason="stop")]),
                ScriptedTurn(chunks=[ScriptedChunk(text="B 回答", finish_reason="stop")]),
                ScriptedTurn(chunks=[ScriptedChunk(text="B 追加", finish_reason="stop")]),
            ]
        )
        # 移除 A 的凭据
        coordinator = _coordinator(
            storage, provider, [], secrets={"cred-b": "key-b"}
        )
        conversation_a = coordinator.open_new_draft()
        with pytest.raises(CredentialUnavailableError):
            await coordinator.send(
                conversation_a.id, "总结 A", context=SYNTHETIC_EMAIL_A
            )
        assert provider.calls == []

        conversation_b = coordinator.open_new_draft()
        await coordinator.send(
            conversation_b.id, "B 的问题", service_id="service-b"
        )
        await _drain(coordinator)
        assert len(provider.calls) == 1
        assert provider.calls[0]["service_id"] == "service-b"

        # 对 A 的重试/追问仍拒绝，B 收到的额外请求数为零
        with pytest.raises(CredentialUnavailableError):
            await coordinator.send(conversation_a.id, "继续 A")
        assert len(provider.calls) == 1
    finally:
        storage.close()
