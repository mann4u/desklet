"""集成测试：真实 HTTP 流式传输、慢首段可停止、无自动重试。"""

from __future__ import annotations

import asyncio
import time

import pytest

from desklet.core.coordinator import BusyError, Coordinator
from desklet.core.credentials import InMemoryCredentialStore
from desklet.core.events import AnswerDelta, CoreEvent
from desklet.core.models import MessageStatus, ServiceConfig
from desklet.providers.openai_compat import OpenAICompatProvider

from ..fixtures.mock_server import MockChunk, MockOpenAIServer, MockTurn


@pytest.fixture
def server():
    srv = MockOpenAIServer()
    srv.start()
    yield srv
    srv.stop()


def _service(base_url: str) -> ServiceConfig:
    return ServiceConfig(
        id="mock",
        name="Mock",
        base_url=base_url,
        model="mock-model",
        credential_index="mock",
    )


def _coordinator(base_url: str, events: list[CoreEvent]) -> Coordinator:
    return Coordinator(
        provider=OpenAICompatProvider(timeout=5.0),
        credentials=InMemoryCredentialStore({"mock": "test-key"}),
        services={"mock": _service(base_url)},
        emit=events.append,
        default_service_id="mock",
    )


async def _wait_idle(coordinator: Coordinator, timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    while coordinator.is_busy and time.time() < deadline:
        await asyncio.sleep(0.01)


async def test_streams_first_delta_before_completion(server: MockOpenAIServer) -> None:
    server.turns.append(
        MockTurn(
            chunks=[
                MockChunk(text="第一段", delay=0.0),
                MockChunk(text="第二段", delay=0.15, finish_reason="stop"),
            ]
        )
    )
    events: list[CoreEvent] = []
    coordinator = _coordinator(server.base_url, events)
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "总结邮件 A")

    first_delta_at: float | None = None
    deadline = time.time() + 3
    while time.time() < deadline:
        if any(isinstance(e, AnswerDelta) for e in events):
            first_delta_at = time.time()
            break
        await asyncio.sleep(0.005)
    assert first_delta_at is not None
    # 首段在完成之前就可见（此时仍处于生成中）
    assert coordinator.is_busy is True

    await _wait_idle(coordinator)
    answer = conversation.last_assistant_message()
    assert answer is not None
    assert answer.text == "第一段第二段"
    assert answer.status is MessageStatus.COMPLETED
    assert answer.finish_reason == "stop"

    assert len(server.requests) == 1
    request = server.requests[0]
    assert request["authorization"] == "Bearer test-key"
    body = request["body"]
    assert isinstance(body, dict)
    assert body["model"] == "mock-model"
    assert body["stream"] is True
    messages = body["messages"]
    assert isinstance(messages, list)
    assert messages[-1]["content"] == "总结邮件 A"


async def test_slow_first_token_can_be_stopped(server: MockOpenAIServer) -> None:
    server.turns.append(
        MockTurn(
            chunks=[
                MockChunk(text="迟到", delay=2.0, finish_reason="stop"),
            ]
        )
    )
    events: list[CoreEvent] = []
    coordinator = _coordinator(server.base_url, events)
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "问题")
    await asyncio.sleep(0.2)
    assert coordinator.is_busy is True

    started = time.time()
    assert await coordinator.stop() is True
    elapsed = time.time() - started
    assert elapsed < 1.0  # 停止不被慢响应阻塞

    answer = conversation.last_assistant_message()
    assert answer is not None
    assert answer.status is MessageStatus.STOPPED
    assert answer.text == ""
    assert coordinator.is_busy is False


async def test_no_sdk_automatic_retry_on_server_error(server: MockOpenAIServer) -> None:
    server.turns.append(
        MockTurn(status=500, error_body={"error": {"message": "boom", "type": "server_error"}})
    )
    events: list[CoreEvent] = []
    coordinator = _coordinator(server.base_url, events)
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "问题")
    await _wait_idle(coordinator)
    await asyncio.sleep(0.2)  # 留出自动重试窗口

    assert len(server.requests) == 1
    answer = conversation.last_assistant_message()
    assert answer is not None
    assert answer.status is MessageStatus.FAILED
    assert answer.can_retry is True


async def test_repeated_send_clicks_produce_single_request(server: MockOpenAIServer) -> None:
    server.turns.append(
        MockTurn(
            chunks=[
                MockChunk(text="a", delay=0.1),
                MockChunk(text="b", delay=0.1, finish_reason="stop"),
            ]
        )
    )
    events: list[CoreEvent] = []
    coordinator = _coordinator(server.base_url, events)
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "问题")
    for _ in range(3):
        with pytest.raises(BusyError):
            await coordinator.send(conversation.id, "重复")
    await _wait_idle(coordinator)
    assert len(server.requests) == 1
    assert len(conversation.messages) == 2


async def test_failure_then_manual_retry_succeeds(server: MockOpenAIServer) -> None:
    server.turns.extend(
        [
            MockTurn(status=429, error_body={"error": {"message": "slow", "type": "rate_limit"}}),
            MockTurn(chunks=[MockChunk(text="重试成功", finish_reason="stop")]),
        ]
    )
    events: list[CoreEvent] = []
    coordinator = _coordinator(server.base_url, events)
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "问题")
    await _wait_idle(coordinator)
    first = conversation.last_assistant_message()
    assert first is not None
    assert first.status is MessageStatus.FAILED
    assert first.can_retry is True

    await coordinator.retry(conversation.id)
    await _wait_idle(coordinator)
    second = conversation.last_assistant_message()
    assert second is not None
    assert second.text == "重试成功"
    assert second.status is MessageStatus.COMPLETED
    assert len(server.requests) == 2
    # 重试沿用原问题，不拼接旧的半段答案
    retry_body = server.requests[1]["body"]
    assert isinstance(retry_body, dict)
    retry_messages = retry_body["messages"]
    assert isinstance(retry_messages, list)
    assert retry_messages[-1]["content"] == "问题"
    assert len(retry_messages) == 1


async def test_truncated_stream_marked_truncated(server: MockOpenAIServer) -> None:
    server.turns.append(
        MockTurn(chunks=[MockChunk(text="很长", finish_reason="length")])
    )
    events: list[CoreEvent] = []
    coordinator = _coordinator(server.base_url, events)
    conversation = coordinator.open_new_draft()
    await coordinator.send(conversation.id, "问题")
    await _wait_idle(coordinator)
    answer = conversation.last_assistant_message()
    assert answer is not None
    assert answer.status is MessageStatus.TRUNCATED
    assert answer.finish_reason == "length"
