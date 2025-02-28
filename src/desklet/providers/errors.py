"""把 SDK / 网络异常归类为界面可用的失败类型。"""

from __future__ import annotations

from ..core.models import FailureKind


class ProviderError(Exception):
    """服务适配层统一异常。"""

    def __init__(
        self,
        kind: FailureKind,
        message: str,
        *,
        retryable: bool | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.status_code = status_code
        if retryable is None:
            retryable = kind in _RETRYABLE
        self.retryable = retryable


_RETRYABLE = frozenset(
    {
        FailureKind.RATE_LIMIT,
        FailureKind.TIMEOUT,
        FailureKind.CONNECTION,
        FailureKind.SERVER,
        FailureKind.STREAM_INCOMPLETE,
        FailureKind.UNKNOWN,
    }
)


def classify_openai_error(exc: BaseException) -> ProviderError:
    """按 openai SDK 的异常层次归类，未知异常落到 UNKNOWN。"""
    import openai

    if isinstance(exc, ProviderError):
        return exc
    if isinstance(exc, openai.AuthenticationError):
        return ProviderError(FailureKind.AUTH, "鉴权失败：请检查服务密钥", status_code=401)
    if isinstance(exc, openai.PermissionDeniedError):
        return ProviderError(FailureKind.AUTH, "没有访问权限：请检查服务配置", status_code=403)
    if isinstance(exc, openai.NotFoundError):
        return ProviderError(
            FailureKind.MODEL_NOT_FOUND, "模型或接口地址不存在：请检查服务配置", status_code=404
        )
    if isinstance(exc, openai.RateLimitError):
        return ProviderError(FailureKind.RATE_LIMIT, "服务限流：请稍后重试", status_code=429)
    if isinstance(exc, openai.BadRequestError):
        return ProviderError(FailureKind.BAD_REQUEST, "请求被拒绝：请检查模型与参数", status_code=400)
    if isinstance(exc, openai.APITimeoutError):
        return ProviderError(FailureKind.TIMEOUT, "请求超时：可手动重试")
    if isinstance(exc, openai.APIConnectionError):
        return ProviderError(FailureKind.CONNECTION, "连接失败：请检查网络后重试")
    if isinstance(exc, openai.InternalServerError):
        return ProviderError(FailureKind.SERVER, "服务暂时不可用：请稍后重试", status_code=500)
    if isinstance(exc, openai.APIStatusError):
        status = getattr(exc, "status_code", None)
        kind = FailureKind.SERVER if status and status >= 500 else FailureKind.UNKNOWN
        return ProviderError(kind, f"服务返回错误（HTTP {status}）", status_code=status)
    return ProviderError(FailureKind.UNKNOWN, f"未知错误：{exc}")
