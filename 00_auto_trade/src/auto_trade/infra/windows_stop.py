"""Windows-local graceful-stop signal for the hidden paper-shadow runtime.

``CREATE_NO_WINDOW`` processes cannot reliably receive console Ctrl events.  A
named kernel event gives ``crypto_ctl`` a local, non-persistent request channel;
the runtime still owns all cleanup through ``RuntimeController.stop``.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
from pathlib import Path
from typing import Union


_EVENT_MODIFY_STATE = 0x0002
_SYNCHRONIZE = 0x00100000
_WAIT_OBJECT_0 = 0x00000000
_WAIT_TIMEOUT = 0x00000102


def stop_event_name(data_dir: Union[str, Path]) -> str:
    resolved = str(Path(data_dir).resolve()).casefold().encode("utf-8")
    digest = hashlib.sha256(resolved).hexdigest()[:24]
    return rf"Local\CryptoProject.PaperShadow.Stop.{digest}"


def _kernel32():
    if os.name != "nt":
        raise OSError("Windows named stop events are only available on Windows")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p]
    kernel32.CreateEventW.restype = ctypes.c_void_p
    kernel32.OpenEventW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
    kernel32.OpenEventW.restype = ctypes.c_void_p
    kernel32.SetEvent.argtypes = [ctypes.c_void_p]
    kernel32.SetEvent.restype = ctypes.c_int
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.WaitForSingleObject.restype = ctypes.c_uint32
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    return kernel32


class WindowsStopEvent:
    """Runtime-owned manual-reset event; one instance per resolved data directory."""

    def __init__(self, data_dir: Union[str, Path]) -> None:
        self.name = stop_event_name(data_dir)
        self._kernel = _kernel32()
        self._handle = self._kernel.CreateEventW(None, True, False, self.name)
        if not self._handle:
            raise OSError(ctypes.get_last_error(), f"CreateEventW failed for {self.name}")

    def wait(self, timeout_ms: int = 500) -> bool:
        if not self._handle:
            raise RuntimeError("Windows stop event is closed")
        result = self._kernel.WaitForSingleObject(self._handle, max(0, int(timeout_ms)))
        if result == _WAIT_OBJECT_0:
            return True
        if result == _WAIT_TIMEOUT:
            return False
        raise OSError(ctypes.get_last_error(), f"WaitForSingleObject failed: {result}")

    def set(self) -> None:
        if self._handle and not self._kernel.SetEvent(self._handle):
            raise OSError(ctypes.get_last_error(), f"SetEvent failed for {self.name}")

    def close(self) -> None:
        if self._handle:
            handle, self._handle = self._handle, None
            if not self._kernel.CloseHandle(handle):
                raise OSError(ctypes.get_last_error(), f"CloseHandle failed for {self.name}")

    def __enter__(self) -> "WindowsStopEvent":
        return self

    def __exit__(self, *_args) -> None:
        self.close()


def signal_stop_event(data_dir: Union[str, Path]) -> bool:
    """Signal an existing runtime event; return False when no runtime owns it."""

    kernel = _kernel32()
    handle = kernel.OpenEventW(
        _EVENT_MODIFY_STATE | _SYNCHRONIZE,
        False,
        stop_event_name(data_dir),
    )
    if not handle:
        return False
    try:
        if not kernel.SetEvent(handle):
            raise OSError(ctypes.get_last_error(), "SetEvent failed")
        return True
    finally:
        kernel.CloseHandle(handle)


__all__ = ["WindowsStopEvent", "signal_stop_event", "stop_event_name"]
