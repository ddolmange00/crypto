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
from typing import Any, Dict, Optional, Sequence, Union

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


# Windows priority-class bits (SetPriorityClass). ``PROCESS_MODE_BACKGROUND_BEGIN`` puts the CALLING
# process into background mode: CPU, I/O and memory priority all lowered in one call — the right
# shape for a one-shot batch job that reads gigabytes. It is only valid on the current process.
_BELOW_NORMAL_PRIORITY_CLASS = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
_PROCESS_MODE_BACKGROUND_BEGIN = 0x00100000


def yield_to_foreground(kind: str) -> str:
    """Lower THIS process below the live bot; returns a one-line description of what was applied.

    2026-09-13 (session §4.28/§4.33/§4.35): the Desk's background loops and its 30-minute LLM brief
    job (a 1–2 GB read burst on start) shared the bot's disk at normal priority and starved the
    bot's scan/manage/exit lanes into consecutive timeouts, worker deaths and kill trips. Display
    and interpretation work must yield to the trading process — so the desk and every batch job it
    spawns demote THEMSELVES at start, whoever launched them (ctl, the desktop app, or the orca
    orchestrator relaunching a stopped desk).

    ``kind="batch"``: full Windows background mode (CPU + I/O + memory) — one-shot jobs.
    ``kind="desk"``: BELOW_NORMAL CPU and LOW I/O via psutil when importable (project venv);
    without psutil (system interpreter) BELOW_NORMAL CPU only, and the line says so.
    Never raises on failure — priority is a courtesy to the bot, not a precondition of running.
    """
    if kind not in ("batch", "desk"):
        raise ValueError(f"unknown yield kind: {kind!r}")
    if not _IS_WINDOWS:
        return f"{kind}: priority unchanged (non-Windows)"
    # Everything below is best effort (astra A6b #7): a failing ionice()/SetPriorityClass must
    # not abort the caller — the desk calls this before it binds its HTTP port.
    try:
        return _yield_to_foreground_windows(kind)
    except Exception as exc:  # noqa: BLE001 — surfaced in the returned line, never raised
        return f"{kind}: priority not applied ({type(exc).__name__}: {exc})"


def _yield_to_foreground_windows(kind: str) -> str:
    import ctypes

    kernel32 = ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.SetPriorityClass.restype = ctypes.c_int
    handle = kernel32.GetCurrentProcess()
    if kind == "batch":
        if kernel32.SetPriorityClass(handle, _PROCESS_MODE_BACKGROUND_BEGIN):
            return "batch: background mode (cpu/io/memory low)"
        err = kernel32.GetLastError()
        ok = kernel32.SetPriorityClass(handle, _BELOW_NORMAL_PRIORITY_CLASS)
        return f"batch: background mode refused (err={err}); below-normal cpu {'applied' if ok else 'refused'}"
    try:
        import psutil
    except ImportError:
        ok = kernel32.SetPriorityClass(handle, _BELOW_NORMAL_PRIORITY_CLASS)
        return f"desk: below-normal cpu {'applied' if ok else 'refused'}; io priority unchanged (psutil missing)"
    me = psutil.Process()
    me.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    me.ionice(psutil.IOPRIO_LOW)
    return "desk: below-normal cpu + low io (psutil)"


def detached_popen_kwargs() -> Dict[str, Any]:
    """Background child that outlives the parent UI process (no console).

    Children start BELOW_NORMAL: every caller of this helper launches display/interpretation work
    (the desk from the desktop app, the desk's own jobs), never the bot (``crypto_ctl`` does not use
    it) — see :func:`yield_to_foreground`.
    """
    if not _IS_WINDOWS:
        return {"start_new_session": True}
    flags = subprocess.CREATE_NEW_PROCESS_GROUP | _CREATE_NO_WINDOW | _BELOW_NORMAL_PRIORITY_CLASS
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
