"""全局快捷键注册：Windows RegisterHotKey 实现与冲突降级。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

#: Windows RegisterHotKey 修饰键常量。
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

_MODIFIER_NAMES = {
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "meta": MOD_WIN,
}

_SPECIAL_KEYS = {
    "space": 0x20,
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "tab": 0x09,
    "backspace": 0x08,
    "delete": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
}


class HotkeyFormatError(ValueError):
    """快捷键文本无法解析。"""


def parse_hotkey(spec: str) -> tuple[int, int]:
    """把 ``Ctrl+Alt+Space`` 解析为 (modifiers, virtual_key)。"""
    parts = [part.strip() for part in spec.split("+") if part.strip()]
    if not parts:
        raise HotkeyFormatError("快捷键不能为空")
    modifiers = 0
    key: str | None = None
    for part in parts:
        lowered = part.lower()
        if lowered in _MODIFIER_NAMES:
            modifiers |= _MODIFIER_NAMES[lowered]
            continue
        if key is not None:
            raise HotkeyFormatError(f"快捷键包含多个主键：{spec}")
        key = part
    if key is None:
        raise HotkeyFormatError(f"快捷键缺少主键：{spec}")
    return modifiers, _virtual_key(key)


def _virtual_key(key: str) -> int:
    lowered = key.lower()
    if lowered in _SPECIAL_KEYS:
        return _SPECIAL_KEYS[lowered]
    if len(lowered) == 1 and lowered.isalpha():
        return ord(lowered.upper())
    if len(lowered) == 1 and lowered.isdigit():
        return ord(lowered)
    if lowered.startswith("f") and lowered[1:].isdigit():
        number = int(lowered[1:])
        if 1 <= number <= 24:
            return 0x70 + number - 1
    raise HotkeyFormatError(f"不支持的按键：{key}")


def format_hotkey(spec: str) -> str:
    """规范化为 ``Ctrl+Alt+Space`` 形式，无法解析时原样返回。"""
    try:
        modifiers, vk = parse_hotkey(spec)
    except HotkeyFormatError:
        return spec
    names = []
    if modifiers & MOD_CONTROL:
        names.append("Ctrl")
    if modifiers & MOD_ALT:
        names.append("Alt")
    if modifiers & MOD_SHIFT:
        names.append("Shift")
    if modifiers & MOD_WIN:
        names.append("Win")
    names.append(_key_name(vk))
    return "+".join(names)


def _key_name(vk: int) -> str:
    for name, code in _SPECIAL_KEYS.items():
        if code == vk:
            return name.capitalize() if name != "esc" else "Esc"
    if 0x70 <= vk <= 0x87:
        return f"F{vk - 0x70 + 1}"
    if 0x30 <= vk <= 0x39:
        return chr(vk)
    if 0x41 <= vk <= 0x5A:
        return chr(vk)
    return f"VK_{vk}"


@dataclass(frozen=True)
class HotkeyResult:
    registered: bool
    spec: str
    reason: str | None = None


class HotkeyBackend(Protocol):
    def register(self, spec: str, callback: Callable[[], None]) -> HotkeyResult:
        """注册全局快捷键；冲突或失败时返回未注册及原因。"""
        ...

    def unregister(self) -> None:
        ...


class NullHotkeyBackend:
    """非 Windows 平台：不注册全局快捷键，保留托盘入口。"""

    def register(self, spec: str, callback: Callable[[], None]) -> HotkeyResult:
        return HotkeyResult(False, spec, "当前平台不支持全局快捷键，请使用托盘入口")

    def unregister(self) -> None:
        return None
