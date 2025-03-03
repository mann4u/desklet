"""Windows 凭据管理器访问（仅 Windows 可用，其他平台不可导入）。"""

from __future__ import annotations

import sys


class WindowsCredentialStore:
    """用 Win32 CredWrite/CredRead/CredDelete 存取密钥。

    配置里只保存 ``credential_index``；密钥不写入普通文件。写入失败返回
    False，由调用方提示重新配置。
    """

    def __init__(self, *, target_prefix: str = "Desklet:") -> None:
        self._prefix: str = target_prefix

    @staticmethod
    def _require_windows() -> None:
        if sys.platform != "win32":
            raise RuntimeError("WindowsCredentialStore 仅在 Windows 可用")

    def _target(self, credential_index: str) -> str:
        self._require_windows()
        return f"{self._prefix}{credential_index}"

    def get(self, credential_index: str) -> str | None:
        from .wincred import cred_read

        return cred_read(self._target(credential_index))

    def set(self, credential_index: str, secret: str) -> bool:
        from .wincred import cred_write

        return cred_write(self._target(credential_index), secret)

    def delete(self, credential_index: str) -> bool:
        from .wincred import cred_delete

        return cred_delete(self._target(credential_index))
