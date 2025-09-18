"""测试替身：内存凭据存储与内存仓储。"""

from __future__ import annotations

from desklet.core.models import Conversation, ServiceConfig


class InMemoryCredentialStore:
    """测试与演示用内存凭据存储。"""

    def __init__(self, secrets: dict[str, str] | None = None) -> None:
        self._secrets = dict(secrets or {})

    def get(self, credential_index: str) -> str | None:
        return self._secrets.get(credential_index)

    def set(self, credential_index: str, secret: str) -> bool:
        self._secrets[credential_index] = secret
        return True

    def delete(self, credential_index: str) -> None:
        self._secrets.pop(credential_index, None)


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
