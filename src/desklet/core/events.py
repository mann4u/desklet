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
    #: 是否为手动重试（重试不新增用户消息）。
    retry: bool = False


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
    #: 最终写入本地历史是否失败；为 True 时界面提示未保存并提供复制入口。
    save_failed: bool = False


CoreEvent = RequestStarted | AnswerDelta | RequestFinished
