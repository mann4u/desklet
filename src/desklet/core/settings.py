"""应用设置模型。"""

from __future__ import annotations

from dataclasses import dataclass

CONFIG_VERSION = 1


@dataclass
class AppSettings:
    default_service_id: str | None = None
    hotkey: str = "Ctrl+Alt+Space"
    config_version: int = CONFIG_VERSION
