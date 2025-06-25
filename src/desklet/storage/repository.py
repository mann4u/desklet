"""SQLite 仓储：服务配置、对话、消息与生成尝试。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from ..core.models import (
    Conversation,
    FailureKind,
    Message,
    MessageStatus,
    Role,
    ServiceConfig,
)
from .db import Database


class SqliteStorage:
    """面向核心层的本地存储实现。"""

    def __init__(self, path: Path) -> None:
        self._db = Database(path)

    @property
    def database(self) -> Database:
        return self._db

    def open(self) -> None:
        self._db.open()

    def close(self) -> None:
        self._db.close()

    # ---------------------------------------------------------------- 服务

    def upsert_service(self, service: ServiceConfig) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO services(id, name, base_url, model, credential_index, enabled, created_at) "
                "VALUES(?,?,?,?,?,?,strftime('%s','now')) "
                "ON CONFLICT(id) DO UPDATE SET name=excluded.name, base_url=excluded.base_url, "
                "model=excluded.model, credential_index=excluded.credential_index, "
                "enabled=excluded.enabled",
                (
                    service.id,
                    service.name,
                    service.base_url,
                    service.model,
                    service.credential_index,
                    1 if service.enabled else 0,
                ),
            )

    def list_services(self) -> dict[str, ServiceConfig]:
        rows = self._db.connection.execute(
            "SELECT id, name, base_url, model, credential_index, enabled FROM services ORDER BY created_at, id"
        ).fetchall()
        return {
            row["id"]: ServiceConfig(
                id=row["id"],
                name=row["name"],
                base_url=row["base_url"],
                model=row["model"],
                credential_index=row["credential_index"],
                enabled=bool(row["enabled"]),
            )
            for row in rows
        }

    def delete_service(self, service_id: str) -> None:
        """删除服务配置；历史保留原服务标识，不删除对话。"""
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM services WHERE id=?", (service_id,))

    # ---------------------------------------------------------------- 设置

    def get_setting(self, key: str) -> str | None:
        row = self._db.connection.execute(
            "SELECT value FROM settings WHERE key=?", (key,)
        ).fetchone()
        return row["value"] if row else None

    def set_setting(self, key: str, value: str | None) -> None:
        with self._db.transaction() as conn:
            if value is None:
                conn.execute("DELETE FROM settings WHERE key=?", (key,))
            else:
                conn.execute(
                    "INSERT INTO settings(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value),
                )

    # ---------------------------------------------------------------- 对话

    def save_conversation(self, conversation: Conversation) -> None:
        """保存整段对话（含消息）；服务绑定首次发送后固定。"""
        with self._db.transaction() as conn:
            existing = conn.execute(
                "SELECT service_id, bound FROM conversations WHERE id=?",
                (conversation.id,),
            ).fetchone()
            bound_service = conversation.service_id
            bound = 1 if conversation.bound else 0
            if existing is not None and existing["bound"]:
                # 已绑定对话不改变服务标识
                bound_service = existing["service_id"]
                bound = 1
            conn.execute(
                "INSERT INTO conversations(id, service_id, bound, title, created_at, last_sent_at) "
                "VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET service_id=excluded.service_id, "
                "bound=excluded.bound, title=excluded.title, last_sent_at=excluded.last_sent_at",
                (
                    conversation.id,
                    bound_service,
                    bound,
                    _title_of(conversation),
                    conversation.created_at,
                    conversation.last_sent_at,
                ),
            )
            conn.execute("DELETE FROM messages WHERE conversation_id=?", (conversation.id,))
            for seq, message in enumerate(conversation.messages):
                conn.execute(
                    "INSERT INTO messages(id, conversation_id, seq, role, text, status, "
                    "request_id, finish_reason, failure_kind, error_detail, question, context) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        message.id,
                        conversation.id,
                        seq,
                        message.role.value,
                        message.text,
                        message.status.value,
                        message.request_id,
                        message.finish_reason,
                        message.failure_kind.value if message.failure_kind else None,
                        message.error_detail,
                        message.question,
                        message.context,
                    ),
                )

    def load_conversation(self, conversation_id: str) -> Conversation | None:
        row = self._db.connection.execute(
            "SELECT id, service_id, bound, created_at, last_sent_at FROM conversations WHERE id=?",
            (conversation_id,),
        ).fetchone()
        if row is None:
            return None
        return self._hydrate(row)

    def list_conversations(self) -> list[Conversation]:
        """按最后发送时间倒序返回仍存在的对话。"""
        rows = self._db.connection.execute(
            "SELECT id, service_id, bound, created_at, last_sent_at FROM conversations "
            "ORDER BY COALESCE(last_sent_at, created_at) DESC, created_at DESC"
        ).fetchall()
        return [self._hydrate(row) for row in rows]

    def last_sent_conversation(self) -> Conversation | None:
        rows = self._db.connection.execute(
            "SELECT id FROM conversations WHERE last_sent_at IS NOT NULL "
            "ORDER BY last_sent_at DESC LIMIT 1"
        ).fetchall()
        if not rows:
            return None
        return self.load_conversation(rows[0]["id"])

    def delete_conversation(self, conversation_id: str) -> bool:
        """整段删除对话、消息与生成尝试；服务配置与密钥保留。"""
        deleted = False
        with self._db.transaction() as conn:
            conn.execute(
                "DELETE FROM attempts WHERE conversation_id=?", (conversation_id,)
            )
            conn.execute(
                "DELETE FROM messages WHERE conversation_id=?", (conversation_id,)
            )
            cursor = conn.execute(
                "DELETE FROM conversations WHERE id=?", (conversation_id,)
            )
            deleted = cursor.rowcount > 0
        return deleted

    def record_attempt(
        self,
        *,
        request_id: str,
        conversation_id: str,
        answer_message_id: str,
        model: str,
        status: str,
        finish_reason: str | None = None,
        created_at: float = 0.0,
        question_message_id: str | None = None,
    ) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO attempts(request_id, conversation_id, question_message_id, "
                "answer_message_id, model, finish_reason, status, created_at) "
                "VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(request_id) DO UPDATE SET status=excluded.status, "
                "finish_reason=excluded.finish_reason",
                (
                    request_id,
                    conversation_id,
                    question_message_id,
                    answer_message_id,
                    model,
                    finish_reason,
                    status,
                    created_at,
                ),
            )

    def _hydrate(self, row: sqlite3.Row) -> Conversation:
        messages = [
            Message(
                id=item["id"],
                role=Role(item["role"]),
                text=item["text"],
                status=MessageStatus(item["status"]),
                request_id=item["request_id"],
                finish_reason=item["finish_reason"],
                failure_kind=FailureKind(item["failure_kind"])
                if item["failure_kind"]
                else None,
                error_detail=item["error_detail"],
                question=item["question"],
                context=item["context"] or "",
            )
            for item in self._db.connection.execute(
                "SELECT id, role, text, status, request_id, finish_reason, failure_kind, "
                "error_detail, question, context FROM messages WHERE conversation_id=? "
                "ORDER BY seq",
                (row["id"],),
            ).fetchall()
        ]
        return Conversation(
            id=row["id"],
            service_id=row["service_id"],
            bound=bool(row["bound"]),
            messages=messages,
            created_at=row["created_at"],
            last_sent_at=row["last_sent_at"],
        )


def _title_of(conversation: Conversation) -> str:
    for message in conversation.messages:
        if message.role is Role.USER:
            return message.text.strip().splitlines()[0][:80] if message.text.strip() else ""
    return ""
