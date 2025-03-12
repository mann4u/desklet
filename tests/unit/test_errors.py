"""错误归类测试。"""

from __future__ import annotations

import httpx2
import openai
import pytest

from desklet.core.models import FailureKind
from desklet.providers.errors import ProviderError, classify_openai_error


def _request() -> httpx2.Request:
    return httpx2.Request("POST", "https://example.invalid/v1/chat/completions")


def _response(status: int) -> httpx2.Response:
    return httpx2.Response(status, request=_request())


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (
            openai.AuthenticationError("bad", response=_response(401), body=None),
            FailureKind.AUTH,
        ),
        (
            openai.PermissionDeniedError("no", response=_response(403), body=None),
            FailureKind.AUTH,
        ),
        (
            openai.NotFoundError("missing", response=_response(404), body=None),
            FailureKind.MODEL_NOT_FOUND,
        ),
        (
            openai.RateLimitError("slow", response=_response(429), body=None),
            FailureKind.RATE_LIMIT,
        ),
        (
            openai.BadRequestError("bad", response=_response(400), body=None),
            FailureKind.BAD_REQUEST,
        ),
        (
            openai.InternalServerError("boom", response=_response(500), body=None),
            FailureKind.SERVER,
        ),
        (
            openai.APITimeoutError(request=_request()),
            FailureKind.TIMEOUT,
        ),
        (
            openai.APIConnectionError(request=_request()),
            FailureKind.CONNECTION,
        ),
        (RuntimeError("weird"), FailureKind.UNKNOWN),
    ],
)
def test_classify_openai_error(exc: BaseException, expected: FailureKind) -> None:
    error = classify_openai_error(exc)
    assert isinstance(error, ProviderError)
    assert error.kind is expected
    assert error.message
