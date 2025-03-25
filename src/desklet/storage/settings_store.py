"""本地设置存储：v0.2 使用应用数据目录下的 JSON 文件。"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from ..core.settings import CONFIG_VERSION, AppSettings


def default_app_data_dir() -> Path:
    """数据库与设置放在当前用户应用数据目录，和程序文件分开。"""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "Desklet"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "desklet"


class SettingsStore:
    """读写应用设置；文件损坏时回退默认值并保留原文件。"""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> AppSettings:
        if not self._path.exists():
            return AppSettings()
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return AppSettings()
        if not isinstance(data, dict):
            return AppSettings()
        try:
            version = int(data.get("config_version", CONFIG_VERSION))
        except (TypeError, ValueError):
            version = CONFIG_VERSION
        return AppSettings(
            default_service_id=data.get("default_service_id"),
            hotkey=data.get("hotkey") or AppSettings().hotkey,
            config_version=version,
        )

    def save(self, settings: AppSettings) -> bool:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "default_service_id": settings.default_service_id,
                "hotkey": settings.hotkey,
                "config_version": settings.config_version,
            }
            temp = self._path.with_suffix(".tmp")
            temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(self._path)
        except OSError:
            return False
        return True
