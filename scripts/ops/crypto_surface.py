"""v3 Desk surface (`crypto-surface`, 127.0.0.1:9113) — ensure / teardown / status.

The surface is the read-only Svelte desk over `data/runtime_v3/readmodel` (ARCHITECTURE.md §1-4:
zero ledger/write authority). This script only starts, probes and stops that one process; it never
touches the resident, the ledger or the kill authority. The commander center and its keepalive job
call `--ensure` / `--teardown` (control/registry), Tailscale serves `:8446` → 9113.

Ownership: a process is ours only when its executable is this repo's `crypto-surface.exe` and it
listens on the configured port — another project's process on the port is never killed.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[2]
HOST, PORT = "127.0.0.1", 9113
EXE_CANDIDATES = (
    ROOT / "rust/target/release/crypto-surface.exe",
    ROOT / "rust/target/debug/crypto-surface.exe",
)
READMODEL = ROOT / "data/runtime_v3/readmodel"
DIST = ROOT / "ui/desk/dist"
LIFECYCLE = ROOT / "data/runtime_v3/lifecycle"  # ctl desire file, read-only for /api/v1/control
FEED = ROOT / "data" / "runtime_v3" / "deskfeed"  # crypto_desk_feed.py snapshots (ARCHITECTURE §3-2 row z)
REQUESTS = ROOT / "data" / "runtime_v3" / "desk_backtests" / "requests"  # desk backtest queue (row ab)
LOG = ROOT / "logs/crypto_surface.log"
HEALTH_URL = f"http://{HOST}:{PORT}/api/v1/health"
READY_TIMEOUT_S = 20.0
STOP_GRACE_S = 5.0


def read_health(timeout: float = 2.0) -> dict | None:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=timeout) as response:
            if response.status != 200:
                return None
            return json.loads(response.read().decode("utf-8") or "{}")
    except (OSError, ValueError):
        return None


def find_owned() -> list[psutil.Process]:
    """Processes listening on PORT whose executable is one of this repo's surface binaries."""
    allowed = {str(path.resolve()).lower() for path in EXE_CANDIDATES}
    owned = []
    for conn in psutil.net_connections(kind="tcp"):
        if conn.status != psutil.CONN_LISTEN or not conn.laddr or conn.laddr.port != PORT:
            continue
        if conn.pid is None:
            continue
        try:
            proc = psutil.Process(conn.pid)
            if str(Path(proc.exe()).resolve()).lower() in allowed:
                owned.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return owned


def find_port_owner() -> int | None:
    for conn in psutil.net_connections(kind="tcp"):
        if conn.status == psutil.CONN_LISTEN and conn.laddr and conn.laddr.port == PORT:
            return conn.pid
    return None


def resolve_exe() -> Path:
    for path in EXE_CANDIDATES:
        if path.is_file():
            return path
    raise FileNotFoundError("crypto-surface.exe not built (cargo build -p crypto-surface)")


def spawn_surface() -> subprocess.Popen:
    exe = resolve_exe()
    if not (DIST / "index.html").is_file():
        raise FileNotFoundError("ui/desk/dist missing (pnpm --dir ui/desk build)")
    READMODEL.mkdir(parents=True, exist_ok=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(exe), "--readmodel-root", str(READMODEL), "--dist", str(DIST), "--bind", f"{HOST}:{PORT}",
           "--lifecycle-root", str(LIFECYCLE), "--feed-root", str(FEED), "--requests-root", str(REQUESTS)]
    stamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    handle = LOG.open("a", encoding="utf-8")
    handle.write(f"\n===== crypto_surface start {stamp} :: {' '.join(cmd)} =====\n")
    handle.flush()
    kwargs: dict = {"cwd": str(ROOT), "stdout": handle, "stderr": subprocess.STDOUT,
                    "stdin": subprocess.DEVNULL, "close_fds": True}
    if sys.platform == "win32":
        # Display layer stays below the resident (same rule as the Arm A desk, hot-fix 7).
        kwargs["creationflags"] = (subprocess.CREATE_NEW_PROCESS_GROUP
                                   | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
                                   | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000))
    return subprocess.Popen(cmd, **kwargs)


def ensure() -> int:
    if find_owned() and read_health() is not None:
        print(f"surface: running on {HOST}:{PORT}")
        return 0
    foreign = find_port_owner()
    if foreign is not None and not find_owned():
        print(f"surface: port {PORT} is held by a foreign process pid={foreign}; not touching it")
        return 2
    for proc in find_owned():  # listening but unhealthy: restart our own process only
        stop_process(proc)
    proc = spawn_surface()
    deadline = time.monotonic() + READY_TIMEOUT_S
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            print(f"surface: exited early rc={proc.returncode} (see {LOG})")
            return 1
        if read_health() is not None:
            print(f"surface: started pid={proc.pid} on {HOST}:{PORT}")
            return 0
        time.sleep(0.5)
    print(f"surface: no health within {READY_TIMEOUT_S:.0f}s (pid={proc.pid}, see {LOG})")
    return 1


def stop_process(proc: psutil.Process) -> None:
    try:
        proc.terminate()
        proc.wait(timeout=STOP_GRACE_S)
    except psutil.TimeoutExpired:
        proc.kill()
    except psutil.NoSuchProcess:
        pass


def teardown() -> int:
    owned = find_owned()
    for proc in owned:
        stop_process(proc)
    print(f"surface: stopped {len(owned)} owned process(es)")
    return 0


def status() -> int:
    owned = find_owned()
    health = read_health()
    print(json.dumps({"owned_pids": [p.pid for p in owned], "port": PORT,
                      "healthy": health is not None, "health": health}, ensure_ascii=False))
    return 0 if owned and health is not None else 1


DESK_RELAYS = ("crypto_book_relay.py", "crypto_liq_relay.py")  # 호가 · 청산 체결 (row z)


def book_relay(verb: str) -> None:
    """The desk relays (orderbook, liquidation prints) live and die with the desk server (row z)."""
    for name in DESK_RELAYS:
        relay = ROOT / "scripts/ops" / name
        try:
            done = subprocess.run([sys.executable, str(relay), verb], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        except (OSError, subprocess.TimeoutExpired) as error:
            print(f"{name} {verb}: {type(error).__name__}")
            continue
        print((done.stdout or done.stderr).strip().splitlines()[-1] if (done.stdout or done.stderr) else f"{name} {verb}: rc={done.returncode}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--ensure", action="store_true")
    group.add_argument("--teardown", action="store_true")
    group.add_argument("--status", action="store_true")
    args = parser.parse_args()
    if args.ensure:
        rc = ensure()
        if rc == 0:
            book_relay("--ensure")
        return rc
    if args.teardown:
        book_relay("--teardown")
        return teardown()
    return status()


if __name__ == "__main__":
    raise SystemExit(main())
