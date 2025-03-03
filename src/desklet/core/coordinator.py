"""对话协调器：唯一活动请求、事件归属与终态幂等。"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field

from ..providers.base import Provider, StreamEnd, TextDelta
from ..providers.errors import ProviderError
from .credentials import CredentialStore
from .events import AnswerDelta, CoreEvent, RequestFinished, RequestStarted
from .models import (
    TRUNCATED_FINISH_REASONS,
    Conversation,
    FailureKind,
    Message,
    MessageStatus,
    RequestStatus,
    Role,
    ServiceConfig,
)

#: 连接类失败：保留已收文字并标记「已中断」，允许手动重试。
INTERRUPTED_KINDS = frozenset({FailureKind.CONNECTION, FailureKind.TIMEOUT})


class CoordinatorError(Exception):
    """协调器拒绝动作的统一基类。"""


class BusyError(CoordinatorError):
    """已有生成任务在运行。"""


class EmptyInputError(CoordinatorError):
    """问题为空。"""


class UnknownServiceError(CoordinatorError):
    """服务配置不存在或已禁用。"""


class CredentialUnavailableError(CoordinatorError):
    """取不到服务凭据。"""


class NoRetryableMessageError(CoordinatorError):
    """目标消息不存在或不允许重试。"""


@dataclass
class _ActiveRequest:
    request_id: str
    conversation_id: str
    answer_message_id: str
    service: ServiceConfig
    question: str
    context: str
    task: asyncio.Task[None] | None = None
    finished: bool = False


@dataclass
class Coordinator:
    """维护可见对话、最近发送的对话与唯一活动请求。

    - 所有状态变更都在同一个 asyncio 事件循环线程上执行。
    - 事件通过 ``emit`` 回调发出；界面只显示与当前请求匹配的内容。
    - 终态只接受一次，迟到事件直接丢弃。
    """

    provider: Provider
    credentials: CredentialStore
    services: Mapping[str, ServiceConfig]
    emit: Callable[[CoreEvent], None]
    default_service_id: str | None = None
    clock: Callable[[], float] = field(default=time.time)
    id_factory: Callable[[], str] = field(default=lambda: uuid.uuid4().hex)

    conversations: dict[str, Conversation] = field(default_factory=dict)
    visible_id: str | None = None
    last_sent_conversation_id: str | None = None
    _active: _ActiveRequest | None = None
    _finished_requests: set[str] = field(default_factory=set)

    # ---------------------------------------------------------------- 查询

    @property
    def active_request_id(self) -> str | None:
        if self._active is None or self._active.finished:
            return None
        return self._active.request_id

    @property
    def is_busy(self) -> bool:
        return self.active_request_id is not None

    @property
    def visible(self) -> Conversation | None:
        if self.visible_id is None:
            return None
        return self.conversations.get(self.visible_id)

    def conversation(self, conversation_id: str) -> Conversation:
        return self.conversations[conversation_id]

    def service(self, service_id: str | None) -> ServiceConfig | None:
        if service_id is None:
            return None
        return self.services.get(service_id)

    # ---------------------------------------------------------------- 窗口

    def open_new_draft(self) -> Conversation:
        """普通唤起：新建草稿，使用当前默认服务。"""
        conversation = Conversation(
            id=self.id_factory(),
            service_id=self.default_service_id,
            created_at=self.clock(),
        )
        self.conversations[conversation.id] = conversation
        self.visible_id = conversation.id
        return conversation

    def open_conversation(self, conversation_id: str) -> Conversation:
        """快捷恢复：定位已保留的对话；不存在则新建草稿。"""
        conversation = self.conversations.get(conversation_id)
        if conversation is None:
            return self.open_new_draft()
        self.visible_id = conversation_id
        return conversation

    def restore_recent(self) -> Conversation:
        """恢复最近一次实际发送的对话；没有历史时新建草稿。"""
        if self.last_sent_conversation_id in self.conversations:
            return self.open_conversation(self.last_sent_conversation_id)  # type: ignore[arg-type]
        return self.open_new_draft()

    def set_visible(self, conversation_id: str) -> None:
        """切换可见对话，不影响正在进行的请求。"""
        if conversation_id not in self.conversations:
            raise KeyError(conversation_id)
        self.visible_id = conversation_id

    def set_default_service(self, service_id: str | None) -> None:
        """默认服务只影响新建对话，不改变已绑定对话。"""
        self.default_service_id = service_id

    def set_service_for_draft(self, conversation_id: str, service_id: str) -> None:
        conversation = self.conversations[conversation_id]
        if conversation.bound:
            raise CoordinatorError("对话已绑定服务，不能更改")
        conversation.service_id = service_id

    # ---------------------------------------------------------------- 发送

    async def send(
        self,
        conversation_id: str,
        question: str,
        *,
        context: str = "",
        service_id: str | None = None,
        _retry_of: str | None = None,
    ) -> str:
        """发送问题，返回新的请求标识。

        ``_retry_of`` 为被重试的回答消息 id，仅内部使用。
        """
        if self.is_busy:
            raise BusyError("已有生成任务在进行，完成或停止后再发送")
        if not question.strip():
            raise EmptyInputError("问题不能为空")
        conversation = self.conversations[conversation_id]
        chosen_service_id = conversation.service_id if conversation.bound else (
            service_id or conversation.service_id or self.default_service_id
        )
        config = self.service(chosen_service_id)
        if config is None or not config.enabled:
            raise UnknownServiceError("服务配置不存在或已禁用")
        api_key = self.credentials.get(config.credential_index)
        if not api_key:
            raise CredentialUnavailableError("缺少服务凭据，请重新配置")

        if _retry_of is not None:
            target = conversation.message(_retry_of)
            if target is None:
                raise NoRetryableMessageError("该回答不可重试")
            prompt = self._retry_messages(conversation, target, context)
        else:
            prompt = self._build_messages(conversation, question, context)
        now = self.clock()
        user_message = Message(
            id=self.id_factory(),
            role=Role.USER,
            text=question,
            status=MessageStatus.COMPLETED,
            request_id=None,
        )
        request_id = self.id_factory()
        answer_message = Message(
            id=self.id_factory(),
            role=Role.ASSISTANT,
            text="",
            status=MessageStatus.GENERATING,
            request_id=request_id,
            question=question,
            context=context,
        )
        if _retry_of is None:
            conversation.messages.extend([user_message, answer_message])
        else:
            # 重试沿用原问题：不新增用户消息，只追加新的回答消息。
            conversation.messages.append(answer_message)
        conversation.service_id = config.id
        conversation.bound = True
        conversation.last_sent_at = now
        conversation.draft_text = ""
        self.last_sent_conversation_id = conversation.id

        active = _ActiveRequest(
            request_id=request_id,
            conversation_id=conversation.id,
            answer_message_id=answer_message.id,
            service=config,
            question=question,
            context=context,
        )
        self._active = active
        self.emit(
            RequestStarted(
                conversation_id=conversation.id,
                request_id=request_id,
                answer_message_id=answer_message.id,
                question=question,
            )
        )
        active.task = asyncio.create_task(
            self._run(active, prompt, api_key),
            name=f"desklet-request-{request_id}",
        )
        return request_id

    def _build_messages(
        self, conversation: Conversation, question: str, context: str
    ) -> list[dict[str, str]]:
        """只发送已确认文本、本次问题和当前对话相关上下文。"""
        messages: list[dict[str, str]] = []
        for message in conversation.messages:
            if message.status is MessageStatus.GENERATING:
                continue
            if message.role is Role.USER:
                messages.append({"role": "user", "content": message.text})
            elif message.text.strip():
                messages.append({"role": "assistant", "content": message.text})
        content = f"{context.strip()}\n\n{question}" if context.strip() else question
        messages.append({"role": "user", "content": content})
        return messages

    def _retry_messages(
        self,
        conversation: Conversation,
        target: Message,
        context: str,
    ) -> list[dict[str, str]]:
        """重试只带原问题与原服务，不拼接旧的半段回答，也不重复追加问题。"""
        messages: list[dict[str, str]] = []
        # 重试时，原问题由尾部重新追加；跳过它对应的旧用户消息。
        target_index = conversation.messages.index(target)
        paired_user_index: int | None = None
        for index in range(target_index - 1, -1, -1):
            candidate = conversation.messages[index]
            if candidate.role is Role.USER:
                paired_user_index = index
                break
        for index, message in enumerate(conversation.messages):
            if index >= target_index:
                break
            if index == paired_user_index:
                continue
            if message.status is MessageStatus.GENERATING:
                continue
            if message.role is Role.USER:
                messages.append({"role": "user", "content": message.text})
            elif message.text.strip():
                messages.append({"role": "assistant", "content": message.text})
        question = target.question or ""
        content = f"{context.strip()}\n\n{question}" if context.strip() else question
        messages.append({"role": "user", "content": content})
        return messages

    # ---------------------------------------------------------------- 执行

    async def _run(
        self,
        active: _ActiveRequest,
        prompt: list[dict[str, str]],
        api_key: str,
    ) -> None:
        status = RequestStatus.COMPLETED
        finish_reason: str | None = None
        failure_kind: FailureKind | None = None
        detail: str | None = None
        try:
            async for event in self.provider.stream_chat(
                service=active.service,
                api_key=api_key,
                messages=prompt,
            ):
                if isinstance(event, TextDelta):
                    self._handle_delta(active.request_id, event.text)
                elif isinstance(event, StreamEnd):
                    finish_reason = event.finish_reason
            if finish_reason is None:
                status = RequestStatus.INTERRUPTED
                failure_kind = FailureKind.STREAM_INCOMPLETE
                detail = "未收到有效的结束信息，回答可能不完整"
            elif finish_reason in TRUNCATED_FINISH_REASONS:
                status = RequestStatus.TRUNCATED
            elif finish_reason == "stop":
                status = RequestStatus.COMPLETED
            else:
                status = RequestStatus.INTERRUPTED
                failure_kind = FailureKind.STREAM_INCOMPLETE
                detail = f"结束原因不完整：{finish_reason}"
        except asyncio.CancelledError:
            status = RequestStatus.STOPPED
            detail = "用户已停止"
        except ProviderError as exc:
            failure_kind = exc.kind
            detail = exc.message
            if exc.kind in INTERRUPTED_KINDS:
                status = RequestStatus.INTERRUPTED
            else:
                status = RequestStatus.FAILED
        except Exception as exc:  # noqa: BLE001 - 兜底避免任务静默失败
            failure_kind = FailureKind.UNKNOWN
            detail = f"未知错误：{exc}"
            status = RequestStatus.FAILED
        finally:
            self._finish_request(
                active.request_id,
                status=status,
                finish_reason=finish_reason,
                failure_kind=failure_kind,
                detail=detail,
            )

    def _handle_delta(self, request_id: str, text: str) -> bool:
        """按请求标识归属增量；已结束或非活动请求的增量直接丢弃。"""
        active = self._active
        if active is None or active.request_id != request_id or active.finished:
            return False
        if request_id in self._finished_requests:
            return False
        conversation = self.conversations.get(active.conversation_id)
        if conversation is None:
            return False
        message = conversation.message(active.answer_message_id)
        if message is None or message.status is not MessageStatus.GENERATING:
            return False
        if not text:
            return True
        message.text += text
        self.emit(
            AnswerDelta(
                conversation_id=active.conversation_id,
                request_id=request_id,
                text=text,
            )
        )
        return True

    def _finish_request(
        self,
        request_id: str,
        *,
        status: RequestStatus,
        finish_reason: str | None = None,
        failure_kind: FailureKind | None = None,
        detail: str | None = None,
    ) -> bool:
        """终态只接受一次。"""
        active = self._active
        if active is None or active.request_id != request_id or active.finished:
            return False
        active.finished = True
        self._finished_requests.add(request_id)
        if self._active is active:
            self._active = None
        conversation = self.conversations.get(active.conversation_id)
        if conversation is not None:
            message = conversation.message(active.answer_message_id)
            if message is not None and message.status is MessageStatus.GENERATING:
                message.status = MessageStatus(status.value)
                message.finish_reason = finish_reason
                message.failure_kind = failure_kind
                message.error_detail = detail
        self.emit(
            RequestFinished(
                conversation_id=active.conversation_id,
                request_id=request_id,
                status=status,
                finish_reason=finish_reason,
                failure_kind=failure_kind,
                detail=detail,
            )
        )
        return True

    # ---------------------------------------------------------------- 停止

    async def stop(self) -> bool:
        """通知后台取消当前请求，保留已收到的文字。"""
        active = self._active
        if active is None or active.finished or active.task is None:
            return False
        active.task.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await active.task
        return True

    # ---------------------------------------------------------------- 重试

    async def retry(self, conversation_id: str, message_id: str | None = None) -> str:
        """手动重试：新请求标识，沿用原问题与原服务，不拼接旧半段答案。"""
        conversation = self.conversations[conversation_id]
        target = (
            conversation.message(message_id)
            if message_id is not None
            else conversation.last_assistant_message()
        )
        if target is None or not target.can_retry or target.question is None:
            raise NoRetryableMessageError("该回答不可重试")
        if self.is_busy:
            raise BusyError("已有生成任务在进行，完成或停止后再发送")
        if not conversation.bound or conversation.service_id is None:
            raise UnknownServiceError("对话未绑定服务")
        return await self.send(
            conversation_id,
            target.question,
            context=target.context or "",
            _retry_of=target.id,
        )
