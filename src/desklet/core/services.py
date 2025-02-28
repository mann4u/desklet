"""内置服务预设。"""

from __future__ import annotations

from .models import ServiceConfig

DEEPSEEK = ServiceConfig(
    id="deepseek",
    name="DeepSeek",
    base_url="https://api.deepseek.com/v1",
    model="deepseek-chat",
    credential_index="deepseek",
)

DEFAULT_SERVICES: dict[str, ServiceConfig] = {DEEPSEEK.id: DEEPSEEK}
