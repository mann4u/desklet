"""SQLite 连接、版本迁移与备份校验。

- 数据库放在用户应用数据目录，和程序文件分开。
- 升级前备份并校验数据库版本；迁移失败保留原文件，禁止用空库覆盖。
"""

from __future__ import annotations

import shutil
import sqlite3
import time
from pathlib import Path

SCHEMA_VERSION = 1


class StorageError(Exception):
    """本地存储失败（不可写、迁移失败等）。"""


MIGRATIONS: dict[int, str] = {
    1: """
    CREATE TABLE IF NOT EXISTS meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS services (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        base_url TEXT NOT NULL,
        model TEXT NOT NULL,
        credential_index TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1,
        created_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT
    );
    CREATE TABLE IF NOT EXISTS conversations (
        id TEXT PRIMARY KEY,
        service_id TEXT,
        bound INTEGER NOT NULL DEFAULT 0,
        title TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL,
        last_sent_at REAL
    );
    CREATE TABLE IF NOT EXISTS messages (
        id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        seq INTEGER NOT NULL,
        role TEXT NOT NULL,
        text TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL,
        request_id TEXT,
        finish_reason TEXT,
        failure_kind TEXT,
        error_detail TEXT,
        question TEXT,
        context TEXT NOT NULL DEFAULT '',
        UNIQUE(conversation_id, seq)
    );
    CREATE TABLE IF NOT EXISTS attempts (
        request_id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        question_message_id TEXT,
        answer_message_id TEXT NOT NULL,
        model TEXT NOT NULL,
        finish_reason TEXT,
        status TEXT NOT NULL,
        created_at REAL NOT NULL
    );
    """,
}


class Database:
    """单连接 SQLite 封装；连接由同一个后台线程创建、使用并关闭。"""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._conn: sqlite3.Connection | None = None

    @property
    def path(self) -> Path:
        return self._path

    @property
    def connection(self) -> sqlite3.Connection:
        if self._conn is None:
            raise StorageError("数据库尚未打开")
        return self._conn

    def open(self) -> None:
        if self._conn is not None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self._path), check_same_thread=False)
        except (OSError, sqlite3.Error) as exc:
            raise StorageError(f"无法打开数据库：{exc}") from exc
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        self._conn = conn
        try:
            self._migrate()
        except StorageError:
            conn.close()
            self._conn = None
            raise

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    # ---------------------------------------------------------------- 迁移

    def _current_version(self) -> int:
        row = self.connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='meta'"
        ).fetchone()
        if row is None:
            return 0
        value = self.connection.execute(
            "SELECT value FROM meta WHERE key='schema_version'"
        ).fetchone()
        if value is None:
            return 0
        try:
            return int(value["value"])
        except (TypeError, ValueError) as exc:
            raise StorageError(f"数据库版本无法识别：{value['value']}") from exc

    def _migrate(self) -> None:
        version = self._current_version()
        if version > SCHEMA_VERSION:
            raise StorageError(
                f"数据库版本 {version} 高于当前程序支持的 {SCHEMA_VERSION}，请升级程序"
            )
        if version == SCHEMA_VERSION:
            return
        if version > 0:
            backup = self.backup(f"pre-migration-v{version}")
            self.verify_backup(backup)
        for target in range(version + 1, SCHEMA_VERSION + 1):
            script = MIGRATIONS.get(target)
            if script is None:
                raise StorageError(f"缺少迁移脚本：v{target}")
            try:
                self.connection.executescript(script)
                self.connection.execute(
                    "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (str(target),),
                )
                self.connection.commit()
            except sqlite3.Error as exc:
                self.connection.rollback()
                raise StorageError(f"迁移到 v{target} 失败：{exc}") from exc

    # ---------------------------------------------------------------- 备份

    def backup(self, suffix: str) -> Path:
        """复制数据库文件为备份；不覆盖原文件。"""
        target = self._path.with_name(f"{self._path.name}.{suffix}-{int(time.time())}.bak")
        try:
            if self._conn is not None:
                self._conn.commit()
            shutil.copy2(self._path, target)
        except (OSError, sqlite3.Error) as exc:
            raise StorageError(f"备份数据库失败：{exc}") from exc
        return target

    @staticmethod
    def verify_backup(path: Path) -> bool:
        """校验备份可打开且完整。"""
        try:
            conn = sqlite3.connect(str(path))
            try:
                row = conn.execute("PRAGMA integrity_check").fetchone()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise StorageError(f"备份校验失败：{exc}") from exc
        if row is None or row[0] != "ok":
            raise StorageError("备份校验失败：完整性检查未通过")
        return True

    def transaction(self):
        """短事务上下文；失败回滚并转为 StorageError。"""

        class _Tx:
            def __init__(self, conn: sqlite3.Connection) -> None:
                self._conn = conn

            def __enter__(self) -> sqlite3.Connection:
                return self._conn

            def __exit__(self, exc_type, exc, tb) -> bool:
                if exc_type is None:
                    try:
                        self._conn.commit()
                    except sqlite3.Error as error:
                        self._conn.rollback()
                        raise StorageError(f"写入数据库失败：{error}") from error
                else:
                    self._conn.rollback()
                    if isinstance(exc, sqlite3.Error):
                        raise StorageError(f"写入数据库失败：{exc}") from exc
                return False

        return _Tx(self.connection)
