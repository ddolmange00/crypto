#!/usr/bin/env python3
"""CryptoTrader Windows desktop shell — parity with macOS CryptoTraderShell.swift.

Lifecycle (same contract as the Swift app):
  1. On start  → ``pythonw scripts/ops/crypto_desk.py --ensure`` (no console flash)
  2. Show UI   → WebView2 window at http://127.0.0.1:9103/
  3. On close  → ``--teardown`` (hidden; bot lifecycle follows the durable autotrade toggle)

Run (no terminal):
  desktop\\windows\\Launch CryptoTrader.vbs
  or desktop\\windows\\Launch CryptoTrader.bat
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path


def _candidate_roots() -> list[Path]:
    seeds = [Path.cwd(), Path(__file__).resolve().parent]
    if getattr(sys, "frozen", False):
        seeds.insert(0, Path(sys.executable).resolve().parent)
    override = os.environ.get("CRYPTO_PROJECT_ROOT")
    if override:
        seeds.insert(0, Path(override))
    out: list[Path] = []
    for seed in seeds:
        for candidate in (seed, *seed.parents):
            if candidate not in out:
                out.append(candidate)
    return out


def resolve_project_root() -> Path:
    for candidate in _candidate_roots():
        if (
            (candidate / "scripts" / "ops" / "crypto_desk.py").is_file()
            and (candidate / "00_auto_trade" / "src" / "auto_trade").is_dir()
        ):
            return candidate
    raise RuntimeError(
        "CryptoTrader project root not found. Keep CryptoTrader.exe inside this project, "
        "or set CRYPTO_PROJECT_ROOT to the project directory."
    )


ROOT = resolve_project_root()
if str(ROOT / "scripts" / "ops") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts" / "ops"))

from win_process import popen_hidden, prefer_pythonw, run_hidden  # noqa: E402

DESK_SCRIPT = ROOT / "scripts" / "ops" / "crypto_desk.py"
DESK_PORT = os.environ.get("CRYPTO_DESK_PORT") or "9103"
DESK_URL = f"http://127.0.0.1:{DESK_PORT}/"
ERROR_LOG = ROOT / "logs" / "crypto_trader_windows.log"
# A close→immediate-reopen may wait for the prior graceful teardown (bot + dash + desk).
_DESK_ENSURE_TIMEOUT_SECONDS = 75.0
_OWNER_TOKEN = uuid.uuid4().hex


def _write_error_log(message: str) -> None:
    """Persist windowed-shell failures that otherwise have no visible stderr."""

    try:
        ERROR_LOG.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with ERROR_LOG.open("a", encoding="utf-8") as handle:
            handle.write(f"[{stamp}] {message.rstrip()}\n")
    except OSError:
        pass


def _write_stream_safe(stream, message: str) -> None:
    """Best-effort diagnostics for frozen/windowed streams with a legacy code page.

    PyInstaller's windowed traceback stream can still report ``cp949`` even though every
    child is launched with ``-X utf8``.  Never let a secondary diagnostic write replace the
    original Desk failure with ``UnicodeEncodeError``; the full text is already in the UTF-8 log.
    """

    if stream is None:
        return
    try:
        stream.write(message)
        return
    except UnicodeEncodeError:
        encoding = getattr(stream, "encoding", None) or "ascii"
        safe = message.encode(encoding, errors="backslashreplace").decode(encoding)
        try:
            stream.write(safe)
            return
        except (OSError, UnicodeError):
            return
    except OSError:
        return


def _python(*, windowed: bool = True) -> str:
    override = os.environ.get("CRYPTO_OPS_PYTHON")
    if override:
        return prefer_pythonw(override) if windowed else override
    candidates = (
        ROOT / ".venv-win" / "Scripts" / "python.exe",
        ROOT / ".venv" / "Scripts" / "python.exe",
    )
    base = next((str(path) for path in candidates if path.is_file()), sys.executable)
    return prefer_pythonw(base) if windowed else base


def _run_desk_flag(flag: str, *, wait: bool) -> int:
    # Control CLI is short-lived: use python.exe for reliable exit/output semantics. run_hidden /
    # detached CREATE_NO_WINDOW already prevents a console; pythonw is only for the long-lived server.
    cmd = [
        _python(windowed=False),
        "-X",
        "utf8",
        str(DESK_SCRIPT),
        flag,
        "--owner-token",
        _OWNER_TOKEN,
    ]
    if wait:
        try:
            proc = run_hidden(
                cmd,
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=_DESK_ENSURE_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            detail = traceback.format_exc()
            _write_error_log(
                f"desk {flag} timed out after {_DESK_ENSURE_TIMEOUT_SECONDS:.1f}s\n{detail}"
            )
            return 124
        if proc.returncode != 0 and proc.stderr:
            # Surface ensure failure text in the MessageBox path via stderr stash.
            _write_error_log(f"desk {flag} exit={proc.returncode}\n{proc.stderr}")
            _write_stream_safe(sys.stderr, proc.stderr)
        return int(proc.returncode)
    # teardown must not block window close (bot graceful stop can take ~20s)
    ERROR_LOG.parent.mkdir(parents=True, exist_ok=True)
    output = ERROR_LOG.open("ab", buffering=0)
    try:
        popen_hidden(cmd, cwd=ROOT, detached=True, stdout=output, stderr=output)
    finally:
        output.close()
    return 0


def _fail_dialog(message: str) -> None:
    _write_error_log(message)
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, message, "CryptoTrader", 0x10)
    except Exception:
        _write_stream_safe(sys.stderr, message + "\n")


def _self_test() -> dict:
    checks: dict[str, object] = {
        "project_root": str(ROOT),
        "desk_script": DESK_SCRIPT.is_file(),
        "python": _python(windowed=False),
        "python_ok": False,
        "webview": False,
    }
    try:
        probe = run_hidden(
            [_python(windowed=False), "--version"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=15.0,
        )
        checks["python_ok"] = probe.returncode == 0
        checks["python_version"] = (probe.stdout or probe.stderr or "").strip()
    except Exception as exc:
        checks["python_error"] = f"{type(exc).__name__}: {exc}"
    try:
        import webview  # noqa: F401

        checks["webview"] = True
    except Exception as exc:
        checks["webview_error"] = f"{type(exc).__name__}: {exc}"
    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from scripts.llm.ollama_client import ollama_status

        checks["llm"] = ollama_status(timeout=5.0)
    except Exception as exc:
        checks["llm"] = {"available": False, "ready": False, "reason": f"{type(exc).__name__}: {exc}"}
    llm = checks.get("llm") or {}
    checks["ok"] = bool(
        checks["desk_script"]
        and checks["python_ok"]
        and checks["webview"]
        and isinstance(llm, dict)
        and llm.get("ready")
    )
    return checks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--self-test-file")
    args = parser.parse_args(argv)
    if args.self_test or args.self_test_file:
        report = _self_test()
        rendered = json.dumps(report, ensure_ascii=False, indent=2)
        if args.self_test_file:
            Path(args.self_test_file).write_text(rendered, encoding="utf-8")
        else:
            print(rendered)
        return 0 if report.get("ok") else 4

    if not DESK_SCRIPT.is_file():
        _fail_dialog(f"desk script missing:\n{DESK_SCRIPT}")
        return 2

    try:
        import webview
    except ImportError:
        _fail_dialog(
            "pywebview 가 설치되어 있지 않습니다.\n\n"
            "프로젝트 루트에서:\n"
            ".\\.venv-win\\Scripts\\python.exe -m pip install -e \".[desktop]\""
        )
        return 3

    rc = _run_desk_flag("--ensure", wait=True)
    if rc != 0:
        _fail_dialog(
            f"관제 데스크 기동 실패 (exit {rc})\n\n"
            f"터미널에서 확인:\n"
            f"{_python(windowed=False)} scripts\\ops\\crypto_desk.py --ensure\n\n"
            f"참고: 세부 패널이 비어 있는 것은 보통 .env 가 아니라\n"
            f"data\\auto_trade_runtime 에 봇 런타임 DB 가 없을 때입니다."
        )
        return rc

    tore_down = {"done": False}

    def _teardown_once() -> None:
        if tore_down["done"]:
            return
        tore_down["done"] = True
        try:
            _run_desk_flag("--teardown", wait=False)
        except Exception:
            detail = traceback.format_exc()
            _write_error_log(f"teardown exception\n{detail}")
            traceback.print_exc()

    try:
        window = webview.create_window(
            "CryptoTrader",
            DESK_URL,
            # pywebview interprets these as logical pixels and WinForms multiplies them by DPI.
            # The former 1760x1040 became 2640x1560 at this laptop's 150% scaling, larger than
            # its working area, so Windows clamped the oversized window into a screen corner.
            # Start against the OS working area; keep a centered, usable restore size.
            width=1280,
            height=800,
            min_size=(800, 560),
            maximized=True,
            background_color="#000000",
            text_select=True,
        )
        try:
            window.events.closed += lambda: _teardown_once()
        except Exception:
            pass
        webview.start()
    finally:
        _teardown_once()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
