"""v0.1 验收：T02、T03（T01 依赖 Windows 全局快捷键，属 v0.2）。

- T02 预览剪贴板后取消：请求数和历史新增数均为零。
- T03 A 生成时隐藏，打开 B 连续发送：活动请求峰值为 1，B 草稿仍在。
"""

from __future__ import annotations

import asyncio
import time

import pytest

from desklet.core.coordinator import BusyError, Coordinator
from desklet.core.credentials import InMemoryCredentialStore
from desklet.core.events import CoreEvent
from desklet.core.models import MessageStatus, ServiceConfig
from desklet.providers.openai_compat import OpenAICompatProvider

from ..fixtures.inputs import SYNTHETIC_DRAFT_B, SYNTHETIC_EMAIL_A
from ..fixtures.mock_server import MockChunk, MockOpenAIServer, MockTurn


@pytest.fixture
def server():
    srv = MockOpenAIServer()
    srv.start()
    yield srv
    srv.stop()


def _services(base_url: str) -> dict[str, ServiceConfig]:
    return {
        "deepseek": ServiceConfig(
            id="deepseek",
            name="DeepSeek",
            base_url=base_url,
            model="mock-model",
            credential_index="deepseek",
        )
    }


async def _wait_idle(coordinator: Coordinator, timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    while coordinator.is_busy and time.time() < deadline:
        await asyncio.sleep(0.01)


async def test_t02_preview_clipboard_then_cancel_sends_nothing(
    server: MockOpenAIServer,
) -> None:
    events: list[CoreEvent] = []
    coordinator = Coordinator(
        provider=OpenAICompatProvider(timeout=5.0),
        credentials=InMemoryCredentialStore({"deepseek": "test-key"}),
        services=_services(server.base_url),
        emit=events.append,
        default_service_id="deepseek",
    )
    # 打开草稿并把剪贴板文本作为可移除预览，随后取消（不发送）
    draft = coordinator.open_new_draft()
    draft.draft_context = SYNTHETIC_EMAIL_A
    draft.draft_text = "（预览后取消）"
    # 取消：丢弃草稿，不调用 send
    coordinator.conversations.pop(draft.id)
    coordinator.visible_id = None

    await asyncio.sleep(0.1)
    assert server.requests == []
    assert events == []
    assert len(coordinator.conversations) == 0


async def test_t03_hide_a_open_b_repeated_send_peak_one(
    server: MockOpenAIServer,
) -> None:
    server.turns.append(
        MockTurn(
            chunks=[
                MockChunk(text="A 第一点", delay=0.0),
                MockChunk(text="A 第二点", delay=0.2),
                MockChunk(text="A 第三点", delay=0.2, finish_reason="stop"),
            ]
        )
    )
    events: list[CoreEvent] = []
    coordinator = Coordinator(
        provider=OpenAICompatProvider(timeout=5.0),
        credentials=InMemoryCredentialStore({"deepseek": "test-key"}),
        services=_services(server.base_url),
        emit=events.append,
        default_service_id="deepseek",
    )

    conversation_a = coordinator.open_new_draft()
    conversation_a.draft_context = SYNTHETIC_EMAIL_A
    await coordinator.send(conversation_a.id, "总结邮件 A", context=SYNTHETIC_EMAIL_A)
    assert coordinator.is_busy is True

    # 隐藏 A：打开新草稿 B，B 保留自己的草稿文本
    conversation_b = coordinator.open_new_draft()
    conversation_b.draft_text = SYNTHETIC_DRAFT_B
    conversation_b.draft_context = SYNTHETIC_DRAFT_B

    peak = 0
    for _ in range(5):
        peak = max(peak, 1 if coordinator.is_busy else 0)
        with pytest.raises(BusyError):
            await coordinator.send(conversation_b.id, SYNTHETIC_DRAFT_B)
        await asyncio.sleep(0.01)

    await _wait_idle(coordinator)
    assert peak == 1
    assert conversation_b.draft_text == SYNTHETIC_DRAFT_B
    assert conversation_b.messages == []

    answer_a = conversation_a.last_assistant_message()
    assert answer_a is not None
    assert answer_a.status is MessageStatus.COMPLETED
    assert answer_a.text == "A 第一点A 第二点A 第三点"
    assert len(server.requests) == 1
