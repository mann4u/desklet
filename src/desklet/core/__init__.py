"""核心层：对话协调、状态机与数据模型。"""

from .models import (
    Conversation,
    FailureKind,
    Message,
    MessageStatus,
    RequestStatus,
    Role,
    ServiceConfig,
)

__all__ = [
    "Conversation",
    "FailureKind",
    "Message",
    "MessageStatus",
    "RequestStatus",
    "Role",
    "ServiceConfig",
]
