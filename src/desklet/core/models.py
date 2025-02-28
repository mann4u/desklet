"""核心数据模型：对话、消息、服务配置与状态枚举。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Role(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"


class MessageStatus(str, Enum):
    GENERATING = "generating"
    COMPLETED = "completed"
    TRUNCATED = "truncated"
    STOPPED = "stopped"
    INTERRUPTED = "interrupted"
    FAILED = "failed"


class RequestStatus(str, Enum):
    """一次生成尝试的终态。"""

    COMPLETED = "completed"
    TRUNCATED = "truncated"
    STOPPED = "stopped"
    INTERRUPTED = "interrupted"
    FAILED = "failed"


class FailureKind(str, Enum):
    AUTH = "auth"
    MODEL_NOT_FOUND = "model_not_found"
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    CONNECTION = "connection"
    BAD_REQUEST = "bad_request"
    SERVER = "server"
    STREAM_INCOMPLETE = "stream_incomplete"
    UNKNOWN = "unknown"


#: 请求被服务拒绝（而非连接中断），需要用户处理或稍后再试。
REJECTED_KINDS = frozenset(
    {
        FailureKind.AUTH,
        FailureKind.MODEL_NOT_FOUND,
        FailureKind.BAD_REQUEST,
        FailureKind.RATE_LIMIT,
    }
)

#: 可手动重试的失败类型。鉴权/模型/参数错误需先改配置。
RETRYABLE_KINDS = frozenset(
    {
        FailureKind.RATE_LIMIT,
        FailureKind.TIMEOUT,
        FailureKind.CONNECTION,
        FailureKind.SERVER,
        FailureKind.STREAM_INCOMPLETE,
        FailureKind.UNKNOWN,
    }
)

#: 达到上限或结束原因不完整时视为「已截断」的 finish_reason。
TRUNCATED_FINISH_REASONS = frozenset(
    {"length", "content_filter", "insufficient_system_resource", "tool_calls"}
)


@dataclass(frozen=True)
class ServiceConfig:
    id: str
    name: str
    base_url: str
    model: str
    credential_index: str
    enabled: bool = True


@dataclass
class Message:
    id: str
    role: Role
    text: str
    status: MessageStatus
    request_id: str | None = None
    finish_reason: str | None = None
    failure_kind: FailureKind | None = None
    error_detail: str | None = None
    #: 该回答对应的原问题与附加上下文（用于手动重试）。
    question: str | None = None
    context: str = ""

    @property
    def can_retry(self) -> bool:
        if self.role is not Role.ASSISTANT:
            return False
        if self.status is MessageStatus.TRUNCATED:
            return True
        if self.status is MessageStatus.STOPPED:
            return True
        if self.status is MessageStatus.INTERRUPTED:
            return True
        if self.status is MessageStatus.FAILED:
            return self.failure_kind in RETRYABLE_KINDS
        return False


@dataclass
class Conversation:
    id: str
    service_id: str | None = None
    bound: bool = False
    messages: list[Message] = field(default_factory=list)
    draft_text: str = ""
    draft_context: str = ""
    created_at: float = 0.0
    last_sent_at: float | None = None

    def message(self, message_id: str) -> Message | None:
        for msg in self.messages:
            if msg.id == message_id:
                return msg
        return None

    def last_assistant_message(self) -> Message | None:
        for msg in reversed(self.messages):
            if msg.role is Role.ASSISTANT:
                return msg
        return None
