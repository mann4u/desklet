"""Windows RegisterHotKey 实现：独立线程消息循环。"""

from __future__ import annotations

import ctypes
import threading
from collections.abc import Callable
from ctypes import wintypes

from .hotkey import HotkeyResult, parse_hotkey

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012


class _HotkeyThread(threading.Thread):
    def __init__(self, spec: str, callback: Callable[[], None], hotkey_id: int) -> None:
        super().__init__(name="desklet-hotkey", daemon=True)
        self.spec = spec
        self.callback = callback
        self.hotkey_id = hotkey_id
        self.result: HotkeyResult | None = None
        self._ready = threading.Event()
        self._stop_requested = threading.Event()
        self._thread_id: int | None = None

    def run(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        user32.RegisterHotKey.argtypes = [
            wintypes.HWND,
            ctypes.c_int,
            wintypes.UINT,
            wintypes.UINT,
        ]
        user32.RegisterHotKey.restype = wintypes.BOOL
        user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.UnregisterHotKey.restype = wintypes.BOOL
        user32.GetMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
        ]
        user32.GetMessageW.restype = wintypes.BOOL

        # PostThreadMessageW 需要 Win32 线程 ID，而不是 Python 线程标识。
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        self._thread_id = int(kernel32.GetCurrentThreadId())
        try:
            modifiers, vk = parse_hotkey(self.spec)
        except ValueError as exc:
            self.result = HotkeyResult(False, self.spec, str(exc))
            self._ready.set()
            return
        if not user32.RegisterHotKey(None, self.hotkey_id, modifiers, vk):
            error = ctypes.get_last_error()  # type: ignore[attr-defined]
            self.result = HotkeyResult(
                False, self.spec, f"快捷键已被占用或无法注册（错误码 {error}），请在托盘中更换快捷键"
            )
            self._ready.set()
            return
        self.result = HotkeyResult(True, self.spec, None)
        self._ready.set()
        try:
            message = wintypes.MSG()
            while not self._stop_requested.is_set():
                result = user32.GetMessageW(ctypes.byref(message), None, 0, 0)
                if result <= 0:
                    break
                if message.message == WM_HOTKEY and message.wParam == self.hotkey_id:
                    self.callback()
        finally:
            user32.UnregisterHotKey(None, self.hotkey_id)

    def wait_ready(self) -> HotkeyResult:
        self._ready.wait(timeout=3.0)
        return self.result or HotkeyResult(False, self.spec, "快捷键线程未就绪")

    def stop(self) -> None:
        self._stop_requested.set()
        thread_id = self._thread_id
        if thread_id is not None:
            user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
            user32.PostThreadMessageW.argtypes = [
                wintypes.DWORD,
                wintypes.UINT,
                wintypes.WPARAM,
                wintypes.LPARAM,
            ]
            user32.PostThreadMessageW.restype = wintypes.BOOL
            user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0)


class WindowsHotkeyBackend:
    """在 Windows 上注册全局快捷键；冲突时降级为未注册并给出原因。"""

    def __init__(self) -> None:
        self._thread: _HotkeyThread | None = None

    def register(self, spec: str, callback: Callable[[], None]) -> HotkeyResult:
        self.unregister()
        thread = _HotkeyThread(spec, callback, hotkey_id=1)
        thread.start()
        result = thread.wait_ready()
        if result.registered:
            self._thread = thread
        return result

    def unregister(self) -> None:
        if self._thread is not None:
            self._thread.stop()
            self._thread.join(timeout=2.0)
            self._thread = None
