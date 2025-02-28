"""核心层事件：协调器向界面广播的状态变化。"""

from __future__ import annotations

from dataclasses import dataclass

from .models import FailureKind, RequestStatus


@dataclass(frozen=True)
class RequestStarted:
    conversation_id: str
    request_id: str
    answer_message_id: str
    question: str = ""


@dataclass(frozen=True)
class AnswerDelta:
    conversation_id: str
    request_id: str
    text: str


@dataclass(frozen=True)
class RequestFinished:
    conversation_id: str
    request_id: str
    status: RequestStatus
    finish_reason: str | None = None
    failure_kind: FailureKind | None = None
    detail: str | None = None


CoreEvent = RequestStarted | AnswerDelta | RequestFinished
