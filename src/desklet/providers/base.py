"""服务适配接口：流式事件类型与 Provider 协议。"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Protocol

from ..core.models import ServiceConfig


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class StreamEnd:
    """流正常结束。finish_reason 为 None 表示服务未给出有效结束信息。"""

    finish_reason: str | None


ProviderEvent = TextDelta | StreamEnd


class Provider(Protocol):
    def stream_chat(
        self,
        *,
        service: ServiceConfig,
        api_key: str,
        messages: Sequence[dict[str, str]],
    ) -> AsyncIterator[ProviderEvent]:
        """按 Chat Completions 文本流接口产出增量与结束事件。"""
        ...
