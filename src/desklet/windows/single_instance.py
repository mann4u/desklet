"""单实例与前台窗口恢复（Windows 实现，其他平台安全降级）。"""

from __future__ import annotations

import ctypes
import os
import sys
import tempfile
from contextlib import suppress
from pathlib import Path


def acquire_single_instance(name: str = "Desklet.SingleInstance") -> bool:
    """获取单实例锁；已有实例运行时返回 False。"""
    if sys.platform == "win32":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        handle = kernel32.CreateMutexW(None, True, name)
        if not handle:
            return False
        error = ctypes.get_last_error()
        # ERROR_ALREADY_EXISTS = 183
        if error == 183:
            kernel32.CloseHandle(handle)
            return False
        global _MUTEX_HANDLE
        _MUTEX_HANDLE = handle
        return True
    lock_dir = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    lock_path = Path(lock_dir) / f"{name}.lock"
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    global _LOCK_PATH
    _LOCK_PATH = lock_path
    return True


_MUTEX_HANDLE: int | None = None
_LOCK_PATH: Path | None = None


def release_single_instance() -> None:
    global _MUTEX_HANDLE, _LOCK_PATH
    if _MUTEX_HANDLE is not None and sys.platform == "win32":
        ctypes.WinDLL("kernel32").CloseHandle(_MUTEX_HANDLE)  # type: ignore[attr-defined]
        _MUTEX_HANDLE = None
    if _LOCK_PATH is not None:
        with suppress(OSError):
            _LOCK_PATH.unlink(missing_ok=True)
        _LOCK_PATH = None


class ForegroundWindowTracker:
    """记住唤起前的窗口句柄，隐藏后恢复焦点。"""

    def __init__(self) -> None:
        self._handle: int | None = None

    def remember(self) -> None:
        if sys.platform != "win32":
            return
        user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        handle = user32.GetForegroundWindow()
        self._handle = int(handle) if handle else None

    def restore(self) -> bool:
        if sys.platform != "win32" or self._handle is None:
            return False
        user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.SetForegroundWindow.restype = ctypes.c_bool
        return bool(user32.SetForegroundWindow(self._handle))
