"""Autostart the local STOCKBOT dashboard API from the crypto bot.

This module only manages a localhost dashboard process. It does not place,
route, or modify trading orders.
"""
from __future__ import annotations

import logging
import os
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Optional, Union

logger = logging.getLogger("crypto.engine.infra.ops.dashboard_autostart")

DEFAULT_PROJECT_DIR = Path("/Users/ljm/STOCKBOT_V2")
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9000
DEFAULT_LOG_PATH = Path("/tmp/stockbot_dashboard.out")


@dataclass(frozen=True)
class DashboardAutostartResult:
    enabled: bool
    url: str
    started: bool = False
    already_running: bool = False
    pid: Optional[int] = None
    reason: str = ""


def _env_bool(values: Mapping[str, str], name: str, default: bool) -> bool:
    raw = values.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() not in {"0", "false", "no", "off"}


def _env_int(values: Mapping[str, str], name: str, default: int) -> int:
    raw = values.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _env_float(values: Mapping[str, str], name: str, default: float) -> float:
    raw = values.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _port_open(host: str, port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def maybe_start_dashboard_api(
    *,
    project_dir: Optional[Union[str, Path]] = None,
    host: Optional[str] = None,
    port: Optional[int] = None,
    log_path: Optional[Union[str, Path]] = None,
    env: Optional[Mapping[str, str]] = None,
    port_open_fn: Optional[Callable[[str, int], bool]] = None,
    popen_factory: Callable[..., subprocess.Popen] = subprocess.Popen,
) -> DashboardAutostartResult:
    values = dict(os.environ if env is None else env)
    selected_host = host or values.get("CRYPTO_DASHBOARD_HOST") or DEFAULT_HOST
    selected_port = int(
        port
        if port is not None
        else _env_int(values, "CRYPTO_DASHBOARD_PORT", _env_int(values, "PNL_SERVER_PORT", DEFAULT_PORT))
    )
    url = f"http://{selected_host}:{selected_port}"

    # 2026-06-21: default OFF. 이 autostart 가 띄우던 STOCKBOT_V2(9000, pnl_server)는 DEPRECATED
    # (crypto 로직 이중구현 — ops/dashboard.md). 권위 대시보드=V3(9101, crypto_dashboard.json passthrough)는
    # 별도 기동(python3 -m dashboard.app). 즉 봇은 매매→crypto_dashboard.json 만 export 하고 웹 띄우기는 안 함.
    # 명시적으로 CRYPTO_DASHBOARD_AUTOSTART=1 일 때만 (구) V2 autostart(롤백/디버그용).
    if not _env_bool(values, "CRYPTO_DASHBOARD_AUTOSTART", False):
        return DashboardAutostartResult(enabled=False, url=url, reason="disabled")

    checker = port_open_fn or _port_open
    if checker(selected_host, selected_port):
        return DashboardAutostartResult(
            enabled=True,
            url=url,
            already_running=True,
            reason="already_running",
        )

    root = Path(project_dir or values.get("CRYPTO_DASHBOARD_PROJECT_DIR") or DEFAULT_PROJECT_DIR)
    script = root / "scripts" / "start_dashboard.sh"
    if not script.exists():
        return DashboardAutostartResult(
            enabled=True,
            url=url,
            reason=f"start_script_missing:{script}",
        )

    selected_log = Path(log_path or values.get("CRYPTO_DASHBOARD_LOG_PATH") or DEFAULT_LOG_PATH)
    selected_log.parent.mkdir(parents=True, exist_ok=True)
    child_env = dict(os.environ)
    child_env.update(values)

    cmd = [str(script), "--host", selected_host, "--port", str(selected_port)]
    try:
        with selected_log.open("ab") as log_file:
            proc = popen_factory(
                cmd,
                cwd=str(root),
                env=child_env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("dashboard API autostart failed: %s", exc)
        return DashboardAutostartResult(enabled=True, url=url, reason=f"start_failed:{exc}")

    timeout = max(0.0, _env_float(values, "CRYPTO_DASHBOARD_START_WAIT_SEC", 2.0))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if hasattr(proc, "poll") and proc.poll() is not None:
            return DashboardAutostartResult(
                enabled=True,
                url=url,
                pid=getattr(proc, "pid", None),
                reason=f"exited_early:{proc.poll()}",
            )
        if checker(selected_host, selected_port):
            return DashboardAutostartResult(
                enabled=True,
                url=url,
                started=True,
                pid=getattr(proc, "pid", None),
                reason="started",
            )
        time.sleep(0.15)

    return DashboardAutostartResult(
        enabled=True,
        url=url,
        started=True,
        pid=getattr(proc, "pid", None),
        reason="started_pending",
    )


__all__ = ["DashboardAutostartResult", "maybe_start_dashboard_api"]
