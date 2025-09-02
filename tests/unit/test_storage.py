"""v0.3 测试：SQLite 迁移/备份、仓储、删除事务、重启恢复与双服务隔离。"""

from __future__ import annotations

import pytest

from desklet.core.coordinator import (
    ConversationBusyError,
    Coordinator,
    StorageWriteError,
)
from desklet.core.credentials import InMemoryCredentialStore
from desklet.core.events import CoreEvent
from desklet.core.models import FailureKind, MessageStatus, ServiceConfig
from desklet.core.service_registry import (
    ServiceRegistry,
    ServiceRegistryError,
    check_connection,
)
from desklet.providers.errors import ProviderError
from desklet.providers.mock import ScriptedChunk, ScriptedProvider, ScriptedTurn
from desklet.storage.db import SCHEMA_VERSION, Database, StorageError
from desklet.storage.repository import SqliteStorage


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
        await __import__("asyncio").sleep(0)


async def test_sqlite_migration_creates_schema_and_version(tmp_path) -> None:
    storage = SqliteStorage(tmp_path / "desklet.db")
    storage.open()
    try:
        version = storage.database.connection.execute(
            "SELECT value FROM meta WHERE key='schema_version'"
        ).fetchone()
        assert int(version["value"]) == SCHEMA_VERSION
        tables = {
            row["name"]
            for row in storage.database.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert {"services", "settings", "conversations", "messages", "attempts"} <= tables
    finally:
        storage.close()


def test_sqlite_migration_rejects_newer_version(tmp_path) -> None:
    path = tmp_path / "desklet.db"
    db = Database(path)
    db.open()
    db.connection.execute(
        "INSERT INTO meta(key, value) VALUES('schema_version', '99') "
        "ON CONFLICT(key) DO UPDATE SET value='99'"
    )
    db.connection.commit()
    db.close()
    reopened = Database(path)
    with pytest.raises(StorageError):
        reopened.open()
    assert path.exists()  # 原文件保留，不被空库覆盖


def test_sqlite_backup_and_verify(tmp_path) -> None:
    path = tmp_path / "desklet.db"
    db = Database(path)
    db.open()
    backup = db.backup("test")
    assert Database.verify_backup(backup) is True
    db.close()

    broken = tmp_path / "broken.bak"
    broken.write_bytes(b"not a database")
    with pytest.raises(StorageError):
        Database.verify_backup(broken)


async def test_sqlite_conversation_round_trip(tmp_path) -> None:
    storage = SqliteStorage(tmp_path / "desklet.db")
    storage.open()
    try:
        storage.upsert_service(_services()["a"])
        assert set(storage.list_services()) == {"a"}

        events: list[CoreEvent] = []
        provider = ScriptedProvider(
            turns=[ScriptedTurn(chunks=[ScriptedChunk(text="答案", finish_reason="stop")])]
        )
        coordinator = Coordinator(
            provider=provider,
            credentials=InMemoryCredentialStore({"ka": "key-a"}),
            services=_services(),
            emit=events.append,
            default_service_id="a",
            storage=storage,
            clock=lambda: 1000.0,
        )
        conversation = coordinator.open_new_draft()
        conversation.draft_context = "邮件 A"
        request_id = await coordinator.send(conversation.id, "问题", context="邮件 A")
        await _drain(coordinator)

        reloaded = storage.load_conversation(conversation.id)
        assert reloaded is not None
        assert reloaded.bound is True
        assert reloaded.service_id == "a"
        assert [m.text for m in reloaded.messages] == ["问题", "答案"]
        assert reloaded.messages[1].status is MessageStatus.COMPLETED
        attempt = storage.database.connection.execute(
            "SELECT request_id, question_message_id, answer_message_id FROM attempts"
        ).fetchone()
        assert attempt["request_id"] == request_id
        assert attempt["question_message_id"] == reloaded.messages[0].id
        assert attempt["answer_message_id"] == reloaded.messages[1].id
    finally:
        storage.close()


async def test_restart_recovers_interrupted_generation(tmp_path) -> None:
    path = tmp_path / "desklet.db"
    storage = SqliteStorage(path)
    storage.open()
    for service in _services().values():
        storage.upsert_service(service)
    provider = ScriptedProvider(
        turns=[
            ScriptedTurn(
                chunks=[
                    ScriptedChunk(text="半段", delay=0.01),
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
    await __import__("asyncio").sleep(0.05)
    # 模拟程序异常退出：直接关库，不写终态
    storage.close()

    restarted_storage = SqliteStorage(path)
    restarted_storage.open()
    try:
        events: list[CoreEvent] = []
        restarted = Coordinator(
            provider=ScriptedProvider(
                turns=[ScriptedTurn(chunks=[ScriptedChunk(text="重试成功", finish_reason="stop")])]
            ),
            credentials=InMemoryCredentialStore({"ka": "key-a"}),
            services=_services(),
            emit=events.append,
            default_service_id="a",
            storage=restarted_storage,
        )
        loaded = restarted.conversations[conversation.id]
        answer = loaded.last_assistant_message()
        assert answer is not None
        assert answer.status is MessageStatus.INTERRUPTED
        assert answer.failure_kind is FailureKind.CONNECTION
        assert answer.text == "半段"
        assert answer.can_retry is True

        restored = restarted.restore_recent()
        assert restored.id == conversation.id
        await restarted.retry(conversation.id)
        await _drain(restarted)
        retried = restarted.conversations[conversation.id].last_assistant_message()
        assert retried is not None
        assert retried.text == "重试成功"
    finally:
        restarted_storage.close()


async def test_delete_conversation_transaction_and_recovery_entry(tmp_path) -> None:
    storage = SqliteStorage(tmp_path / "desklet.db")
    storage.open()
    try:
        now = [100.0]
        for service in _services().values():
            storage.upsert_service(service)
        coordinator = Coordinator(
            provider=ScriptedProvider(
                turns=[
                    ScriptedTurn(chunks=[ScriptedChunk(text="a", finish_reason="stop")]),
                    ScriptedTurn(chunks=[ScriptedChunk(text="b", finish_reason="stop")]),
                ]
            ),
            credentials=InMemoryCredentialStore({"ka": "key-a", "kb": "key-b"}),
            services=_services(),
            emit=lambda _e: None,
            default_service_id="a",
            storage=storage,
            clock=lambda: now[0],
        )
        first = coordinator.open_new_draft()
        await coordinator.send(first.id, "问题一")
        await _drain(coordinator)
        now[0] = 200.0
        second = coordinator.open_new_draft()
        await coordinator.send(second.id, "问题二")
        await _drain(coordinator)

        assert coordinator.restore_recent().id == second.id
        assert await coordinator.delete_conversation(second.id) is True
        assert storage.load_conversation(second.id) is None
        remaining_attempts = storage.database.connection.execute(
            "SELECT COUNT(*) AS n FROM attempts WHERE conversation_id=?", (second.id,)
        ).fetchone()["n"]
        assert remaining_attempts == 0
        # 服务配置与密钥保留
        assert set(storage.list_services()) == {"a", "b"}
        # 恢复入口刷新到仍存在的最近对话
        assert coordinator.restore_recent().id == first.id
        assert storage.load_conversation(first.id) is not None

        # 删除最后一段后：空白草稿
        assert await coordinator.delete_conversation(first.id) is True
        blank = coordinator.restore_recent()
        assert blank.messages == []
        assert blank.id not in {first.id, second.id}
        assert storage.list_conversations() == []
    finally:
        storage.close()


async def test_delete_refuses_while_generating_then_succeeds_after_stop(tmp_path) -> None:
    storage = SqliteStorage(tmp_path / "desklet.db")
    storage.open()
    try:
        coordinator = Coordinator(
            provider=ScriptedProvider(
                turns=[
                    ScriptedTurn(
                        chunks=[
                            ScriptedChunk(text="片段", delay=0.01),
                            ScriptedChunk(text="迟到", delay=5.0, finish_reason="stop"),
                        ]
                    )
                ]
            ),
            credentials=InMemoryCredentialStore({"ka": "key-a"}),
            services=_services(),
            emit=lambda _e: None,
            default_service_id="a",
            storage=storage,
        )
        conversation = coordinator.open_new_draft()
        await coordinator.send(conversation.id, "问题")
        await __import__("asyncio").sleep(0.05)

        with pytest.raises(ConversationBusyError):
            await coordinator.delete_conversation(conversation.id)
        assert coordinator.is_busy is True  # 取消删除不影响当前请求

        await coordinator.stop()
        assert await coordinator.delete_conversation(conversation.id) is True
        assert storage.load_conversation(conversation.id) is None
        # 迟到的片段不能恢复对话
        assert coordinator._handle_delta(coordinator.active_request_id or "x", "迟到") is False
    finally:
        storage.close()


def test_write_failure_rolls_back_and_keeps_draft() -> None:
    from desklet.core.storage import InMemoryRepository

    repo = InMemoryRepository()
    repo.fail_writes = True
    coordinator = Coordinator(
        provider=ScriptedProvider(),
        credentials=InMemoryCredentialStore({"ka": "key-a"}),
        services=_services(),
        emit=lambda _e: None,
        default_service_id="a",
        storage=repo,
    )
    conversation = coordinator.open_new_draft()
    conversation.draft_text = "草稿必须保留"
    conversation.draft_context = "剪贴板预览"
    original_service_id = conversation.service_id
    with pytest.raises(StorageWriteError):
        __import__("asyncio").run(coordinator.send(conversation.id, "问题"))
    assert conversation.draft_text == "草稿必须保留"
    assert conversation.draft_context == "剪贴板预览"
    assert conversation.service_id == original_service_id
    assert conversation.bound is False
    assert conversation.last_sent_at is None
    assert conversation.messages == []
    assert coordinator.save_error is not None


async def test_sending_clears_draft_preview_after_success() -> None:
    from desklet.core.storage import InMemoryRepository

    coordinator = Coordinator(
        provider=ScriptedProvider(
            turns=[ScriptedTurn(chunks=[ScriptedChunk(text="回答", finish_reason="stop")])]
        ),
        credentials=InMemoryCredentialStore({"ka": "key-a"}),
        services=_services(),
        emit=lambda _e: None,
        default_service_id="a",
        storage=InMemoryRepository(),
    )
    conversation = coordinator.open_new_draft()
    conversation.draft_text = "草稿"
    conversation.draft_context = "预览"
    await coordinator.send(conversation.id, "问题", context="预览")
    assert conversation.draft_text == ""
    assert conversation.draft_context == ""
    await _drain(coordinator)


def test_service_registry_changes_address_creates_new_config() -> None:
    from desklet.core.storage import InMemoryRepository

    repo = InMemoryRepository()
    credentials = InMemoryCredentialStore({"ka": "key-a"})
    registry = ServiceRegistry(repo, credentials)
    created = registry.create(
        service_id="custom",
        name="自定义",
        base_url="https://old.invalid/v1",
        model="m1",
        credential_index="ka",
    )
    assert created.id == "custom"

    # 换密钥不改服务标识
    registry.set_secret("ka", "new-key")
    current = registry.get("custom")
    assert current is not None
    assert current.id == "custom"
    assert credentials.get("ka") == "new-key"

    # 改目标地址生成新配置，旧配置保留但禁用
    updated = registry.update("custom", base_url="https://new.invalid/v1")
    assert updated.id != "custom"
    assert updated.base_url == "https://new.invalid/v1"
    old = registry.get("custom")
    assert old is not None
    assert old.enabled is False
    assert old.base_url == "https://old.invalid/v1"


async def test_connection_test_sends_fixed_prompt_only() -> None:
    provider = ScriptedProvider(
        turns=[ScriptedTurn(chunks=[ScriptedChunk(text="pong", finish_reason="stop")])]
    )
    ok, message = await check_connection(
        provider,
        _services()["a"],
        InMemoryCredentialStore({"ka": "key-a"}),
    )
    assert ok is True
    assert message is None
    assert provider.calls[0]["messages"] == [{"role": "user", "content": "ping"}]

    failed_provider = ScriptedProvider(turns=[ScriptedTurn(error=ProviderError(FailureKind.AUTH, "鉴权失败"))])
    ok, message = await check_connection(
        failed_provider,
        _services()["a"],
        InMemoryCredentialStore({"ka": "key-a"}),
    )
    assert ok is False
    assert "鉴权" in (message or "")


def test_diagnostics_logs_no_user_content(tmp_path) -> None:
    from desklet.core.diagnostics import DiagnosticsLogger
    from desklet.core.events import RequestFinished, RequestStarted
    from desklet.core.models import RequestStatus

    log = DiagnosticsLogger(tmp_path / "diag.log", clock=lambda: 10.0)
    log.handle_event(
        RequestStarted(conversation_id="c1", request_id="r1", answer_message_id="m1", question="秘密问题")
    )
    log.handle_event(
        RequestFinished(
            conversation_id="c1",
            request_id="r1",
            status=RequestStatus.FAILED,
            failure_kind=FailureKind.RATE_LIMIT,
        )
    )
    text = log.path.read_text(encoding="utf-8")
    assert "秘密问题" not in text
    assert "r1" in text
    assert "rate_limit" in text
    assert "elapsed_ms" in text


async def test_idle_timeout_interrupts_stalled_stream() -> None:
    coordinator = Coordinator(
        provider=ScriptedProvider(
            turns=[ScriptedTurn(chunks=[ScriptedChunk(text="慢", delay=5.0, finish_reason="stop")])]
        ),
        credentials=InMemoryCredentialStore({"ka": "key-a"}),
        services=_services(),
        emit=lambda _e: None,
        default_service_id="a",
        idle_timeout=0.1,
    )
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "问题")
    await _drain(coordinator)
    answer = conversation.last_assistant_message()
    assert answer is not None
    assert answer.status is MessageStatus.INTERRUPTED
    assert answer.failure_kind is FailureKind.TIMEOUT
    assert answer.can_retry is True


def test_sqlite_unwritable_reports_error(tmp_path) -> None:
    target = tmp_path / "locked.db"
    target.write_text("", encoding="utf-8")
    db = Database(target)
    db.open()
    try:
        # 把数据库设为只读连接无法写入，验证事务失败被转为 StorageError
        db.connection.execute("PRAGMA query_only = ON")
        with pytest.raises(StorageError), db.transaction() as conn:
            conn.execute("INSERT INTO settings(key, value) VALUES('x','y')")
    finally:
        db.close()


async def test_draft_is_protected_while_another_conversation_generates() -> None:
    from desklet.core.storage import InMemoryRepository

    repo = InMemoryRepository()
    coordinator = Coordinator(
        provider=ScriptedProvider(
            turns=[
                ScriptedTurn(
                    chunks=[
                        ScriptedChunk(text="A1", delay=0.02),
                        ScriptedChunk(text="A2", delay=0.02, finish_reason="stop"),
                    ]
                )
            ]
        ),
        credentials=InMemoryCredentialStore({"ka": "key-a", "kb": "key-b"}),
        services=_services(),
        emit=lambda _e: None,
        default_service_id="a",
        storage=repo,
    )
    conversation_a = coordinator.open_new_draft()
    await coordinator.send(conversation_a.id, "问题 A")
    conversation_b = coordinator.open_new_draft()
    coordinator.set_draft(conversation_b.id, text="B 草稿", context="B 剪贴板")
    await _drain(coordinator)

    assert conversation_b.draft_text == "B 草稿"
    assert conversation_b.draft_context == "B 剪贴板"
    assert conversation_b.messages == []
    answer_a = conversation_a.last_assistant_message()
    assert answer_a is not None
    assert answer_a.text == "A1A2"


async def test_active_conversation_id_tracks_generation() -> None:
    from desklet.core.storage import InMemoryRepository

    coordinator = Coordinator(
        provider=ScriptedProvider(
            turns=[
                ScriptedTurn(
                    chunks=[
                        ScriptedChunk(text="a", delay=0.05, finish_reason="stop")
                    ]
                )
            ]
        ),
        credentials=InMemoryCredentialStore({"ka": "key-a"}),
        services=_services(),
        emit=lambda _e: None,
        default_service_id="a",
        storage=InMemoryRepository(),
    )
    assert coordinator.active_conversation_id is None
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "问题")
    assert coordinator.active_conversation_id == conversation.id
    await _drain(coordinator)
    assert coordinator.active_conversation_id is None


def test_service_registry_rejects_duplicate_id_and_preserves_disabled_state() -> None:
    from desklet.core.storage import InMemoryRepository

    repo = InMemoryRepository()
    registry = ServiceRegistry(repo, InMemoryCredentialStore({"ka": "key-a"}))
    registry.create(
        service_id="custom",
        name="自定义",
        base_url="https://old.invalid/v1",
        model="m1",
        credential_index="ka",
        enabled=False,
    )
    with pytest.raises(ServiceRegistryError):
        registry.create(
            service_id="custom",
            name="重复",
            base_url="https://dup.invalid/v1",
            model="m1",
            credential_index="ka",
        )
    updated = registry.update("custom", base_url="https://new.invalid/v1")
    assert updated.id != "custom"
    assert updated.enabled is False


async def test_connection_test_closes_stream_after_first_event() -> None:
    from desklet.providers.base import StreamEnd, TextDelta

    class ClosingProvider:
        closed = False

        async def stream_chat(self, *, service, api_key, messages):
            try:
                yield TextDelta("pong")
                yield StreamEnd("stop")
            finally:
                ClosingProvider.closed = True

    service = ServiceConfig(
        id="a", name="A", base_url="https://a.invalid/v1", model="ma", credential_index="ka"
    )
    ok, message = await check_connection(
        ClosingProvider(), service, InMemoryCredentialStore({"ka": "key-a"})
    )
    assert ok is True
    assert message is None
    assert ClosingProvider.closed is True
