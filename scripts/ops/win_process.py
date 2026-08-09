"""Windows subprocess helpers — hide console windows for background ops children.

macOS/Linux paths ignore these helpers (empty kwargs / identity).
Used by crypto_ctl / crypto_desk / desktop shell so ``python.exe`` children do not
flash black terminal windows on every ensure/teardown/ctl/notify call.
"""

from __future__ import annotations

import subprocess
import sys
import locale
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union

_IS_WINDOWS = sys.platform == "win32"

# CREATE_NO_WINDOW = 0x08000000 — hide console for console subsystems.
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def is_windows() -> bool:
    return _IS_WINDOWS


def hidden_run_kwargs() -> Dict[str, Any]:
    """kwargs for subprocess.run/Popen so no console window appears on Windows."""
    if not _IS_WINDOWS:
        return {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 0  # SW_HIDE
    return {
        "creationflags": _CREATE_NO_WINDOW,
        "startupinfo": startupinfo,
    }


def detached_popen_kwargs() -> Dict[str, Any]:
    """Background child that outlives the parent UI process (no console)."""
    if not _IS_WINDOWS:
        return {"start_new_session": True}
    flags = subprocess.CREATE_NEW_PROCESS_GROUP | _CREATE_NO_WINDOW
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 0
    return {
        "creationflags": flags,
        "startupinfo": startupinfo,
        # Only the explicitly supplied stdio handles may cross this boundary.
        # In particular, a long-lived detached grandchild must not inherit a
        # caller's capture pipes and keep subprocess.run(...).communicate()
        # waiting forever for EOF after the short control process has exited.
        "close_fds": True,
    }


def prefer_pythonw(python_exe: Union[str, Path]) -> str:
    """Prefer pythonw.exe next to python.exe so GUI/background has no console."""
    if not _IS_WINDOWS:
        return str(python_exe)
    path = Path(python_exe)
    if path.name.lower() == "pythonw.exe":
        return str(path)
    if path.name.lower() in ("python.exe", "python"):
        candidate = path.with_name("pythonw.exe")
        if candidate.is_file():
            return str(candidate)
    # venv layout: Scripts/python.exe → Scripts/pythonw.exe
    sibling = path.parent / "pythonw.exe"
    if sibling.is_file():
        return str(sibling)
    return str(path)


def run_hidden(
    cmd: Sequence[str],
    *,
    cwd: Optional[Union[str, Path]] = None,
    env: Optional[Dict[str, str]] = None,
    timeout: Optional[float] = None,
    capture_output: bool = True,
    text: bool = True,
) -> subprocess.CompletedProcess:
    completed = subprocess.run(
        list(cmd),
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        timeout=timeout,
        capture_output=capture_output,
        text=False,
        stdin=subprocess.DEVNULL,
        **hidden_run_kwargs(),
    )
    if not text:
        return completed

    def decode(value):
        if value is None or isinstance(value, str):
            return value
        encodings = ("utf-8", locale.getencoding(), "mbcs")
        for encoding in encodings:
            try:
                return value.decode(encoding)
            except (LookupError, UnicodeDecodeError):
                continue
        return value.decode("utf-8", errors="replace")

    return subprocess.CompletedProcess(
        completed.args,
        completed.returncode,
        stdout=decode(completed.stdout),
        stderr=decode(completed.stderr),
    )


def popen_hidden(
    cmd: Sequence[str],
    *,
    cwd: Optional[Union[str, Path]] = None,
    env: Optional[Dict[str, str]] = None,
    stdout=None,
    stderr=None,
    stdin=None,
    detached: bool = False,
) -> subprocess.Popen:
    kw: Dict[str, Any] = {}
    if detached:
        kw.update(detached_popen_kwargs())
    else:
        kw.update(hidden_run_kwargs())
    return subprocess.Popen(
        list(cmd),
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        stdout=stdout if stdout is not None else subprocess.DEVNULL,
        stderr=stderr if stderr is not None else subprocess.DEVNULL,
        stdin=stdin if stdin is not None else subprocess.DEVNULL,
        **kw,
    )


__all__ = [
    "detached_popen_kwargs",
    "hidden_run_kwargs",
    "is_windows",
    "popen_hidden",
    "prefer_pythonw",
    "run_hidden",
]
