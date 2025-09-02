"""服务配置管理：自定义地址、模型、凭据索引与连接测试。"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import aclosing

from ..providers.errors import ProviderError
from .credentials import CredentialStore
from .models import ServiceConfig
from .storage import Repository

#: 连接测试只用固定短句，不发送任何用户内容。
CONNECTION_TEST_PROMPT = "ping"


class ServiceRegistryError(Exception):
    """服务配置操作失败。"""


class ServiceRegistry:
    """服务配置的读写与凭据索引管理。

    - 配置只保存 ``credential_index``，密钥交给凭据存储。
    - 改变目标地址（base_url）会生成新的服务配置，不覆盖旧标识。
    - 禁用服务保留历史与原标识；无法取得凭据时只允许阅读或修复。
    """

    def __init__(
        self,
        repository: Repository,
        credentials: CredentialStore,
        *,
        id_factory: Callable[[], str] | None = None,
    ) -> None:
        self._repository = repository
        self._credentials = credentials
        self._id_factory = id_factory

    def list_services(self) -> dict[str, ServiceConfig]:
        return self._repository.list_services()

    def get(self, service_id: str) -> ServiceConfig | None:
        return self._repository.list_services().get(service_id)

    def create(
        self,
        *,
        service_id: str,
        name: str,
        base_url: str,
        model: str,
        credential_index: str,
        enabled: bool = True,
    ) -> ServiceConfig:
        if not service_id.strip():
            raise ServiceRegistryError("服务标识不能为空")
        if not base_url.strip().startswith(("http://", "https://")):
            raise ServiceRegistryError("接口地址必须以 http:// 或 https:// 开头")
        if not model.strip():
            raise ServiceRegistryError("模型不能为空")
        if service_id.strip() in self._repository.list_services():
            raise ServiceRegistryError("服务标识已存在")
        service = ServiceConfig(
            id=service_id.strip(),
            name=name.strip() or service_id.strip(),
            base_url=base_url.strip(),
            model=model.strip(),
            credential_index=credential_index.strip() or service_id.strip(),
            enabled=enabled,
        )
        self._repository.upsert_service(service)
        return service

    def update(self, service_id: str, **changes: object) -> ServiceConfig:
        """修改配置。改变 base_url 时生成新配置标识，旧配置保留为禁用。

        换密钥只更新凭据，不改变服务标识。
        """
        current = self.get(service_id)
        if current is None:
            raise ServiceRegistryError("服务配置不存在")
        new_base_url = str(changes.get("base_url", current.base_url)).strip()
        if new_base_url != current.base_url:
            new_id = self._new_id(service_id)
            replacement = ServiceConfig(
                id=new_id,
                name=str(changes.get("name", current.name)),
                base_url=new_base_url,
                model=str(changes.get("model", current.model)),
                credential_index=str(changes.get("credential_index", current.credential_index)),
                enabled=bool(changes.get("enabled", current.enabled)),
            )
            self._repository.upsert_service(replacement)
            # 旧配置保留但禁用，历史仍指向原标识，禁止向新地址转发旧内容。
            self._repository.upsert_service(
                ServiceConfig(
                    id=current.id,
                    name=current.name,
                    base_url=current.base_url,
                    model=current.model,
                    credential_index=current.credential_index,
                    enabled=False,
                )
            )
            return replacement
        updated = ServiceConfig(
            id=current.id,
            name=str(changes.get("name", current.name)),
            base_url=current.base_url,
            model=str(changes.get("model", current.model)),
            credential_index=str(changes.get("credential_index", current.credential_index)),
            enabled=bool(changes.get("enabled", current.enabled)),
        )
        self._repository.upsert_service(updated)
        return updated

    def set_enabled(self, service_id: str, enabled: bool) -> ServiceConfig:
        return self.update(service_id, enabled=enabled)

    def delete(self, service_id: str) -> None:
        """删除配置；历史保留原服务标识，不删除对话。"""
        self._repository.delete_service(service_id)

    def set_secret(self, credential_index: str, secret: str) -> bool:
        """写入密钥；失败返回 False（不降级到普通文件）。"""
        return self._credentials.set(credential_index, secret)

    def has_secret(self, service_id: str) -> bool:
        service = self.get(service_id)
        if service is None:
            return False
        return bool(self._credentials.get(service.credential_index))

    def _new_id(self, base: str) -> str:
        if self._id_factory is not None:
            return f"{base}-{self._id_factory()}"
        existing = set(self._repository.list_services())
        index = 2
        while f"{base}-{index}" in existing:
            index += 1
        return f"{base}-{index}"


async def check_connection(
    provider,
    service: ServiceConfig,
    credentials: CredentialStore,
) -> tuple[bool, str | None]:
    """连接测试：只发送固定短句，不发送任何用户内容。"""
    api_key = credentials.get(service.credential_index)
    if not api_key:
        return False, "缺少凭据：请先填写密钥"
    try:
        stream = provider.stream_chat(
            service=service,
            api_key=api_key,
            messages=[{"role": "user", "content": CONNECTION_TEST_PROMPT}],
        )
        async with aclosing(stream):
            async for _event in stream:
                break
    except ProviderError as exc:
        return False, exc.message
    return True, None
