"""v1.0 验收：T10 安装、升级、回退与备份恢复。"""

from __future__ import annotations

from pathlib import Path

import pytest

from desklet.core.coordinator import Coordinator
from desklet.core.credentials import InMemoryCredentialStore
from desklet.core.models import MessageStatus, ServiceConfig
from desklet.providers.mock import ScriptedChunk, ScriptedProvider, ScriptedTurn
from desklet.storage.db import SCHEMA_VERSION, Database, StorageError
from desklet.storage.repository import SqliteStorage


def _service() -> ServiceConfig:
    return ServiceConfig(
        id="a", name="A", base_url="https://a.invalid/v1", model="ma", credential_index="ka"
    )


async def _drain(coordinator: Coordinator) -> None:
    while coordinator.is_busy:
        await __import__("asyncio").sleep(0)


async def test_t10_install_upgrade_rollback_with_verified_backup(tmp_path: Path) -> None:
    path = tmp_path / "desklet.db"
    storage = SqliteStorage(path)
    storage.open()
    storage.upsert_service(_service())
    provider = ScriptedProvider(
        turns=[ScriptedTurn(chunks=[ScriptedChunk(text="升级前回答", finish_reason="stop")])]
    )
    coordinator = Coordinator(
        provider=provider,
        credentials=InMemoryCredentialStore({"ka": "key-a"}),
        services={"a": _service()},
        emit=lambda _e: None,
        default_service_id="a",
        storage=storage,
    )
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "升级前问题")
    await _drain(coordinator)

    # 升级：迁移前备份并校验（当前版本已是目标版本，手动模拟一次迁移前备份）
    backup = storage.database.backup("pre-migration-v1")
    assert Database.verify_backup(backup) is True
    assert storage.load_conversation(conversation.id) is not None
    storage.close()

    # 回退：用备份恢复，数据仍可读
    path.unlink()
    path.write_bytes(backup.read_bytes())
    rolled_back = SqliteStorage(path)
    rolled_back.open()
    try:
        version = rolled_back.database.connection.execute(
            "SELECT value FROM meta WHERE key='schema_version'"
        ).fetchone()
        assert int(version["value"]) == SCHEMA_VERSION
        restored = rolled_back.load_conversation(conversation.id)
        assert restored is not None
        assert restored.messages[-1].text == "升级前回答"
        assert restored.messages[-1].status is MessageStatus.COMPLETED
    finally:
        rolled_back.close()


def test_t10_invalid_backup_rejected(tmp_path: Path) -> None:
    broken = tmp_path / "desklet.db.bak"
    broken.write_bytes(b"corrupted")
    with pytest.raises(StorageError):
        Database.verify_backup(broken)
