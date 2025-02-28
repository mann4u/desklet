"""OpenAI 兼容接口适配：异步流式 Chat Completions。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import suppress

from ..core.models import ServiceConfig
from .base import ProviderEvent, StreamEnd, TextDelta
from .errors import ProviderError, classify_openai_error


class OpenAICompatProvider:
    """使用 OpenAI Python SDK 的异步客户端调用文本流接口。

    - 关闭 SDK 自动重试（max_retries=0），重试由用户手动触发。
    - 每个请求独立创建并关闭客户端，避免状态串扰。
    """

    def __init__(self, *, timeout: float = 30.0) -> None:
        self._timeout = timeout

    async def stream_chat(
        self,
        *,
        service: ServiceConfig,
        api_key: str,
        messages: Sequence[dict[str, str]],
    ) -> AsyncIterator[ProviderEvent]:
        from openai import AsyncOpenAI

        client = AsyncOpenAI(
            api_key=api_key,
            base_url=service.base_url,
            max_retries=0,
            timeout=self._timeout,
        )
        stream = None
        try:
            stream = await client.chat.completions.create(
                model=service.model,
                messages=list(messages),  # type: ignore[arg-type]
                stream=True,
            )
            finish_reason: str | None = None
            async for chunk in stream:
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                choice = choices[0]
                delta = getattr(choice, "delta", None)
                content = getattr(delta, "content", None) if delta is not None else None
                if content:
                    yield TextDelta(content)
                reason = getattr(choice, "finish_reason", None)
                if reason is not None:
                    finish_reason = reason
            yield StreamEnd(finish_reason)
        except asyncio.CancelledError:
            raise
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一归类
            raise classify_openai_error(exc) from exc
        finally:
            if stream is not None:
                with suppress(Exception):
                    await stream.close()
            with suppress(Exception):
                await client.close()
