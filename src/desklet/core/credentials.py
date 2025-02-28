"""凭据访问接口：配置只保存凭据索引，不保存密钥本身。"""

from __future__ import annotations

import os
from typing import Protocol


class CredentialStore(Protocol):
    def get(self, credential_index: str) -> str | None:
        """按索引读取密钥；取不到返回 None。"""
        ...

    def set(self, credential_index: str, secret: str) -> bool:
        """写入密钥；失败返回 False（不得降级到普通文件）。"""
        ...


class InMemoryCredentialStore:
    """测试与演示用内存凭据存储。"""

    def __init__(self, secrets: dict[str, str] | None = None) -> None:
        self._secrets = dict(secrets or {})

    def get(self, credential_index: str) -> str | None:
        return self._secrets.get(credential_index)

    def set(self, credential_index: str, secret: str) -> bool:
        self._secrets[credential_index] = secret
        return True

    def delete(self, credential_index: str) -> None:
        self._secrets.pop(credential_index, None)


class EnvCredentialStore:
    """开发期凭据存储：从环境变量读取，永不写入磁盘。"""

    def __init__(self, prefix: str = "DESKLET_") -> None:
        self._prefix = prefix

    def _var(self, credential_index: str) -> str:
        return f"{self._prefix}{credential_index.upper().replace('-', '_')}"

    def get(self, credential_index: str) -> str | None:
        value = os.environ.get(self._var(credential_index))
        return value or None

    def set(self, credential_index: str, secret: str) -> bool:
        return False
