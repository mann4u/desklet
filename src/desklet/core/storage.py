"""核心层存储接口：协调器只依赖此协议，测试可替换为内存实现。"""

from __future__ import annotations

from typing import Protocol

from .models import Conversation, ServiceConfig


class Repository(Protocol):
    def upsert_service(self, service: ServiceConfig) -> None: ...
    def list_services(self) -> dict[str, ServiceConfig]: ...
    def delete_service(self, service_id: str) -> None: ...

    def get_setting(self, key: str) -> str | None: ...
    def set_setting(self, key: str, value: str | None) -> None: ...

    def save_conversation(self, conversation: Conversation) -> None: ...
    def load_conversation(self, conversation_id: str) -> Conversation | None: ...
    def list_conversations(self) -> list[Conversation]: ...
    def last_sent_conversation(self) -> Conversation | None: ...
    def delete_conversation(self, conversation_id: str) -> bool: ...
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
    ) -> None: ...


class InMemoryRepository:
    """测试与演示用内存仓储。"""

    def __init__(self) -> None:
        self.services: dict[str, ServiceConfig] = {}
        self.settings: dict[str, str | None] = {}
        self.conversations: dict[str, Conversation] = {}
        self.attempts: dict[str, dict[str, object]] = {}
        self.fail_writes = False

    def _check(self) -> None:
        if self.fail_writes:
            raise OSError("模拟磁盘写入失败")

    def upsert_service(self, service: ServiceConfig) -> None:
        self._check()
        self.services[service.id] = service

    def list_services(self) -> dict[str, ServiceConfig]:
        return dict(self.services)

    def delete_service(self, service_id: str) -> None:
        self._check()
        self.services.pop(service_id, None)

    def get_setting(self, key: str) -> str | None:
        return self.settings.get(key)

    def set_setting(self, key: str, value: str | None) -> None:
        self._check()
        self.settings[key] = value

    def save_conversation(self, conversation: Conversation) -> None:
        self._check()
        self.conversations[conversation.id] = conversation

    def load_conversation(self, conversation_id: str) -> Conversation | None:
        return self.conversations.get(conversation_id)

    def list_conversations(self) -> list[Conversation]:
        return sorted(
            self.conversations.values(),
            key=lambda c: (c.last_sent_at or 0.0, c.created_at),
            reverse=True,
        )

    def last_sent_conversation(self) -> Conversation | None:
        sent = [c for c in self.conversations.values() if c.last_sent_at is not None]
        if not sent:
            return None
        return max(sent, key=lambda c: c.last_sent_at or 0.0)

    def delete_conversation(self, conversation_id: str) -> bool:
        self._check()
        removed = self.conversations.pop(conversation_id, None)
        for request_id in [
            key
            for key, value in self.attempts.items()
            if value.get("conversation_id") == conversation_id
        ]:
            self.attempts.pop(request_id, None)
        return removed is not None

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
        self.attempts[request_id] = {
            "question_message_id": question_message_id,
            "conversation_id": conversation_id,
            "answer_message_id": answer_message_id,
            "model": model,
            "status": status,
            "finish_reason": finish_reason,
            "created_at": created_at,
        }
