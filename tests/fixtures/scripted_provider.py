"""演示与测试用可编程流式 Provider：可控节奏、可注入错误。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field

from desklet.core.models import FailureKind, ServiceConfig
from desklet.providers.base import ProviderEvent, StreamEnd, TextDelta
from desklet.providers.errors import ProviderError


@dataclass
class ScriptedChunk:
    text: str = ""
    delay: float = 0.0
    finish_reason: str | None = None


@dataclass
class ScriptedTurn:
    chunks: list[ScriptedChunk] = field(default_factory=list)
    error: ProviderError | None = None
    #: 为 True 时流在产出 chunks 后直接结束，不发送 StreamEnd（模拟缺失结束信息）。
    omit_end: bool = False


@dataclass
class ScriptedProvider:
    """按脚本产出增量；记录每次收到的请求，便于断言请求归属与次数。"""

    turns: list[ScriptedTurn] = field(default_factory=list)
    calls: list[dict[str, object]] = field(default_factory=list)

    async def stream_chat(
        self,
        *,
        service: ServiceConfig,
        api_key: str,
        messages: Sequence[dict[str, str]],
    ) -> AsyncIterator[ProviderEvent]:
        self.calls.append(
            {
                "service_id": service.id,
                "base_url": service.base_url,
                "model": service.model,
                "api_key": api_key,
                "messages": list(messages),
            }
        )
        turn = self.turns.pop(0) if self.turns else ScriptedTurn(
            chunks=[ScriptedChunk(text="", finish_reason="stop")]
        )
        if turn.error is not None:
            raise turn.error
        for chunk in turn.chunks:
            if chunk.delay > 0:
                await asyncio.sleep(chunk.delay)
            if chunk.text:
                yield TextDelta(chunk.text)
            if chunk.finish_reason is not None:
                yield StreamEnd(chunk.finish_reason)
                return
        if turn.omit_end:
            return
        yield StreamEnd(None)


def make_error(kind: FailureKind, message: str = "模拟错误") -> ProviderError:
    return ProviderError(kind, message)
