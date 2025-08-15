"""核心层单元测试：状态转换与请求归属。"""

from __future__ import annotations

import asyncio

import pytest

from desklet.core.coordinator import (
    BusyError,
    Coordinator,
    CredentialUnavailableError,
    EmptyInputError,
    NoRetryableMessageError,
    UnknownServiceError,
)
from desklet.core.credentials import InMemoryCredentialStore
from desklet.core.events import AnswerDelta, CoreEvent, RequestFinished, RequestStarted
from desklet.core.models import (
    FailureKind,
    MessageStatus,
    RequestStatus,
    Role,
    ServiceConfig,
)
from desklet.providers.base import StreamEnd, TextDelta
from desklet.providers.errors import ProviderError
from desklet.providers.mock import ScriptedChunk, ScriptedProvider, ScriptedTurn


def make_services() -> dict[str, ServiceConfig]:
    return {
        "deepseek": ServiceConfig(
            id="deepseek",
            name="DeepSeek",
            base_url="https://api.deepseek.com/v1",
            model="deepseek-chat",
            credential_index="deepseek",
        ),
        "other": ServiceConfig(
            id="other",
            name="Other",
            base_url="https://example.invalid/v1",
            model="other-model",
            credential_index="other",
        ),
    }


def make_coordinator(
    *,
    turns: list[ScriptedTurn] | None = None,
    secrets: dict[str, str] | None = None,
) -> tuple[Coordinator, ScriptedProvider, list[CoreEvent]]:
    events: list[CoreEvent] = []
    provider = ScriptedProvider(turns=list(turns or []))
    coordinator = Coordinator(
        provider=provider,
        credentials=InMemoryCredentialStore(
            secrets if secrets is not None else {"deepseek": "k1", "other": "k2"}
        ),
        services=make_services(),
        emit=events.append,
        default_service_id="deepseek",
    )
    return coordinator, provider, events


async def drain(coordinator: Coordinator) -> None:
    while coordinator._active is not None and coordinator._active.task is not None:
        await asyncio.sleep(0)


async def test_send_streams_and_completes() -> None:
    coordinator, provider, events = make_coordinator(
        turns=[
            ScriptedTurn(
                chunks=[
                    ScriptedChunk(text="第一"),
                    ScriptedChunk(text="第二", finish_reason="stop"),
                ]
            )
        ]
    )
    conversation = coordinator.open_new_draft()
    request_id = await coordinator.send(conversation.id, "问题")
    await drain(coordinator)

    answer = conversation.last_assistant_message()
    assert answer is not None
    assert answer.text == "第一第二"
    assert answer.status is MessageStatus.COMPLETED
    assert answer.finish_reason == "stop"
    assert isinstance(events[0], RequestStarted)
    assert isinstance(events[1], AnswerDelta)
    finished = [e for e in events if isinstance(e, RequestFinished)]
    assert len(finished) == 1
    assert finished[0].status is RequestStatus.COMPLETED
    assert provider.calls[0]["service_id"] == "deepseek"
    assert provider.calls[0]["api_key"] == "k1"
    last = conversation.last_assistant_message()
    assert last is not None
    assert request_id == last.request_id


async def test_only_one_active_request() -> None:
    coordinator, provider, _ = make_coordinator(
        turns=[
            ScriptedTurn(
                chunks=[ScriptedChunk(text="a", delay=0.05, finish_reason="stop")]
            ),
            ScriptedTurn(chunks=[ScriptedChunk(text="b", finish_reason="stop")]),
        ]
    )
    first = coordinator.open_new_draft()
    await coordinator.send(first.id, "问题一")
    with pytest.raises(BusyError):
        await coordinator.send(first.id, "问题二")
    await drain(coordinator)
    assert len(provider.calls) == 1
    assert len(first.messages) == 2


async def test_delta_is_attributed_to_original_conversation_when_hidden() -> None:
    coordinator, _, events = make_coordinator(
        turns=[
            ScriptedTurn(
                chunks=[
                    ScriptedChunk(text="A1", delay=0.02),
                    ScriptedChunk(text="A2", delay=0.02, finish_reason="stop"),
                ]
            )
        ]
    )
    conversation_a = coordinator.open_new_draft()
    await coordinator.send(conversation_a.id, "总结邮件 A")
    conversation_b = coordinator.open_new_draft()
    conversation_b.draft_text = "翻译草稿 B"
    coordinator.set_visible(conversation_b.id)
    await drain(coordinator)

    answer_a = conversation_a.last_assistant_message()
    assert answer_a is not None
    assert answer_a.text == "A1A2"
    assert conversation_b.messages == []
    assert conversation_b.draft_text == "翻译草稿 B"
    deltas = [e for e in events if isinstance(e, AnswerDelta)]
    assert all(d.conversation_id == conversation_a.id for d in deltas)


async def test_late_delta_after_finish_is_dropped() -> None:
    coordinator, _, events = make_coordinator(
        turns=[ScriptedTurn(chunks=[ScriptedChunk(text="ok", finish_reason="stop")])]
    )
    conversation = coordinator.open_new_draft()
    request_id = await coordinator.send(conversation.id, "问题")
    await drain(coordinator)

    assert coordinator._handle_delta(request_id, "迟到片段") is False
    answer = conversation.last_assistant_message()
    assert answer is not None
    assert answer.text == "ok"
    assert len([e for e in events if isinstance(e, AnswerDelta)]) == 1


async def test_stop_keeps_partial_text_and_marks_stopped() -> None:
    coordinator, _, _ = make_coordinator(
        turns=[
            ScriptedTurn(
                chunks=[
                    ScriptedChunk(text="半段", delay=0.01),
                    ScriptedChunk(text="未到", delay=5.0, finish_reason="stop"),
                ]
            )
        ]
    )
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "问题")
    await asyncio.sleep(0.05)
    assert await coordinator.stop() is True

    answer = conversation.last_assistant_message()
    assert answer is not None
    assert answer.text == "半段"
    assert answer.status is MessageStatus.STOPPED
    assert coordinator.is_busy is False


async def test_truncated_finish_reason() -> None:
    coordinator, _, _ = make_coordinator(
        turns=[ScriptedTurn(chunks=[ScriptedChunk(text="长", finish_reason="length")])]
    )
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "问题")
    await drain(coordinator)
    answer = conversation.last_assistant_message()
    assert answer is not None
    assert answer.status is MessageStatus.TRUNCATED
    assert answer.can_retry is True


async def test_missing_finish_reason_is_not_complete() -> None:
    coordinator, _, _ = make_coordinator(
        turns=[ScriptedTurn(chunks=[ScriptedChunk(text="半")], omit_end=True)]
    )
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "问题")
    await drain(coordinator)
    answer = conversation.last_assistant_message()
    assert answer is not None
    assert answer.status is MessageStatus.INTERRUPTED
    assert answer.failure_kind is FailureKind.STREAM_INCOMPLETE
    assert answer.text == "半"


async def test_connection_error_interrupted_and_retryable() -> None:
    coordinator, provider, _ = make_coordinator(
        turns=[
            ScriptedTurn(error=ProviderError(FailureKind.CONNECTION, "断流")),
            ScriptedTurn(chunks=[ScriptedChunk(text="重试成功", finish_reason="stop")]),
        ]
    )
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "问题")
    await drain(coordinator)
    answer = conversation.last_assistant_message()
    assert answer is not None
    assert answer.status is MessageStatus.INTERRUPTED
    assert answer.can_retry is True

    await coordinator.retry(conversation.id)
    await drain(coordinator)
    retried = conversation.last_assistant_message()
    assert retried is not None
    assert retried is not answer
    assert retried.text == "重试成功"
    assert len(provider.calls) == 2
    # 重试沿用原问题与原服务，不拼接旧的半段答案
    second_messages = provider.calls[1]["messages"]
    assert isinstance(second_messages, list)
    last_prompt = second_messages[-1]
    assert isinstance(last_prompt, dict)
    assert last_prompt["content"] == "问题"
    assert provider.calls[1]["service_id"] == "deepseek"


async def test_auth_failure_is_failed_and_not_retryable() -> None:
    coordinator, _, _ = make_coordinator(
        turns=[ScriptedTurn(error=ProviderError(FailureKind.AUTH, "鉴权失败"))]
    )
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "问题")
    await drain(coordinator)
    answer = conversation.last_assistant_message()
    assert answer is not None
    assert answer.status is MessageStatus.FAILED
    assert answer.failure_kind is FailureKind.AUTH
    assert answer.can_retry is False
    with pytest.raises(NoRetryableMessageError):
        await coordinator.retry(conversation.id)


async def test_validation_errors() -> None:
    coordinator, provider, _ = make_coordinator()
    conversation = coordinator.open_new_draft()
    with pytest.raises(EmptyInputError):
        await coordinator.send(conversation.id, "   ")
    with pytest.raises(UnknownServiceError):
        await coordinator.send(conversation.id, "问题", service_id="missing")

    no_key = Coordinator(
        provider=provider,
        credentials=InMemoryCredentialStore({}),
        services=make_services(),
        emit=lambda _e: None,
        default_service_id="deepseek",
    )
    draft = no_key.open_new_draft()
    with pytest.raises(CredentialUnavailableError):
        await no_key.send(draft.id, "问题")
    assert provider.calls == []


async def test_restore_recent_uses_last_sent_conversation() -> None:
    coordinator, _, _ = make_coordinator(
        turns=[
            ScriptedTurn(chunks=[ScriptedChunk(text="a", finish_reason="stop")]),
            ScriptedTurn(chunks=[ScriptedChunk(text="b", finish_reason="stop")]),
        ]
    )
    first = coordinator.open_new_draft()
    await coordinator.send(first.id, "问题一")
    await drain(coordinator)
    second = coordinator.open_new_draft()
    await coordinator.send(second.id, "问题二")
    await drain(coordinator)

    restored = coordinator.restore_recent()
    assert restored.id == second.id
    # 新建草稿不自动带入旧对话内容
    fresh = coordinator.open_new_draft()
    assert fresh.messages == []


async def test_delta_ignores_unknown_request_id() -> None:
    coordinator, _, _ = make_coordinator(
        turns=[ScriptedTurn(chunks=[ScriptedChunk(text="x", delay=0.02, finish_reason="stop")])]
    )
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "问题")
    assert coordinator._handle_delta("not-this-request", "乱入") is False
    await drain(coordinator)
    answer = conversation.last_assistant_message()
    assert answer is not None
    assert answer.text == "x"


def test_message_can_retry_matrix() -> None:
    from desklet.core.models import Message

    def assistant(status: MessageStatus, kind: FailureKind | None = None) -> Message:
        return Message(
            id="m",
            role=Role.ASSISTANT,
            text="",
            status=status,
            failure_kind=kind,
        )

    assert assistant(MessageStatus.COMPLETED).can_retry is False
    assert assistant(MessageStatus.TRUNCATED).can_retry is True
    assert assistant(MessageStatus.STOPPED).can_retry is True
    assert assistant(MessageStatus.INTERRUPTED).can_retry is True
    assert assistant(MessageStatus.FAILED, FailureKind.TIMEOUT).can_retry is True
    assert assistant(MessageStatus.FAILED, FailureKind.AUTH).can_retry is False
    assert Message(id="u", role=Role.USER, text="", status=MessageStatus.COMPLETED).can_retry is False


def test_provider_protocol_types() -> None:
    assert TextDelta("x").text == "x"
    assert StreamEnd(None).finish_reason is None


def test_package_version_is_release_candidate() -> None:
    import desklet

    assert desklet.__version__ == "1.0.0"


async def test_stop_immediately_after_send_finalizes_stopped() -> None:
    coordinator, _, events = make_coordinator(
        turns=[ScriptedTurn(chunks=[ScriptedChunk(text="迟到", delay=1.0, finish_reason="stop")])]
    )
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "问题")
    # 任务尚未被事件循环执行就立即停止
    assert await coordinator.stop() is True
    assert coordinator.is_busy is False
    answer = conversation.last_assistant_message()
    assert answer is not None
    assert answer.status is MessageStatus.STOPPED
    finished = [e for e in events if isinstance(e, RequestFinished)]
    assert len(finished) == 1
    assert finished[0].status is RequestStatus.STOPPED


async def test_interrupted_partial_answer_is_not_sent_as_context() -> None:
    coordinator, provider, _ = make_coordinator(
        turns=[
            ScriptedTurn(
                chunks=[
                    ScriptedChunk(text="半段回答", delay=0.01),
                    ScriptedChunk(text="迟到", delay=5.0, finish_reason="stop"),
                ]
            ),
            ScriptedTurn(chunks=[ScriptedChunk(text="第二问回答", finish_reason="stop")]),
        ]
    )
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "第一问")
    await asyncio.sleep(0.05)
    await coordinator.stop()
    await coordinator.send(conversation.id, "第二问")
    await drain(coordinator)
    sent = provider.calls[1]["messages"]
    assert isinstance(sent, list)
    contents = [m["content"] for m in sent]
    assert "第一问" in contents
    assert "第二问" in contents
    assert "半段回答" not in contents


async def test_history_only_lists_sent_conversations() -> None:
    coordinator, _, _ = make_coordinator(
        turns=[
            ScriptedTurn(chunks=[ScriptedChunk(text="完成", finish_reason="stop")]),
        ]
    )
    draft = coordinator.open_new_draft()
    assert coordinator.history() == []
    await coordinator.send(draft.id, "已发送问题")
    await drain(coordinator)
    coordinator.open_new_draft()
    history = coordinator.history()
    assert [item.id for item in history] == [draft.id]
