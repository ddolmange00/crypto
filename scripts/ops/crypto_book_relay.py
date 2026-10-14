"""Desk orderbook relay — Binance USDⓈ-M public depth stream → `data/runtime_v3/deskfeed/book/<SYM>.json`.

The desk browser cannot reach Binance from every network, and the engine does not publish a point-in-time book yet
(`BOOK_UNAVAILABLE`). This relay keeps one public WebSocket (20 levels, 500 ms) for the five symbols and overwrites
one small JSON per symbol (atomic tmp+replace, row z). Read-only market data: no account, order or signed endpoint
(AGENTS §2). Lifecycle follows the desk server: `crypto_surface.py --ensure/--teardown` call `--ensure/--teardown`.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "runtime_v3" / "deskfeed" / "book"
PID = ROOT / "data" / "runtime_v3" / "deskfeed" / "book_relay.pid"
LOG = ROOT / "logs" / "crypto_book_relay.log"
SYMS = ["BTC", "ETH", "SOL", "XRP", "BNB"]
URL = "wss://fstream.binance.com/stream?streams=" + "/".join(f"{s.lower()}usdt@depth20@500ms" for s in SYMS)
MIN_WRITE_S = 0.45


def write_atomic(path: Path, obj) -> bool:
    """tmp + replace. Windows refuses the replace (WinError 5) while the desk server has the file
    open; that frame is skipped and the next one (>= MIN_WRITE_S later) writes. Before, the error
    ended the stream and reconnected it (`crypto_book_relay.log`, several times a day)."""
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(obj, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, path)
    except PermissionError:
        return False
    return True


async def run() -> None:
    import websockets  # python/.venv (existing dependency)
    OUT.mkdir(parents=True, exist_ok=True)
    last: dict[str, float] = {}
    backoff = 1.0
    while True:
        try:
            async with websockets.connect(URL, ping_interval=20, ping_timeout=20, max_size=2**20) as ws:
                backoff = 1.0
                async for raw in ws:
                    msg = json.loads(raw)
                    data = msg.get("data") or {}
                    sym = (data.get("s") or "").removesuffix("USDT")
                    if sym not in SYMS:
                        continue
                    now = time.time()
                    if now - last.get(sym, 0) < MIN_WRITE_S:
                        continue
                    if write_atomic(OUT / f"{sym}.json", {"s": sym, "E": data.get("E"), "T": data.get("T"), "at": now,
                                                          "b": [[float(p), float(q)] for p, q in data.get("b", [])],
                                                          "a": [[float(p), float(q)] for p, q in data.get("a", [])]}):
                        last[sym] = now
        except Exception as error:  # noqa: BLE001 — reconnect on any stream failure, log the reason
            print(f"{time.strftime('%H:%M:%S')} stream lost: {type(error).__name__}: {str(error)[:160]}; retry in {backoff:.0f}s", flush=True)
            await asyncio.sleep(backoff)
            backoff = min(60.0, backoff * 2)


def alive(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace").stdout
    return str(pid) in out and "python" in out.lower()


def current_pid() -> int | None:
    try:
        pid = int(PID.read_text().strip())
    except (OSError, ValueError):
        return None
    return pid if alive(pid) else None


def ensure() -> int:
    pid = current_pid()
    if pid:
        print(f"book relay: running pid={pid}")
        return 0
    LOG.parent.mkdir(parents=True, exist_ok=True)
    PID.parent.mkdir(parents=True, exist_ok=True)
    log = open(LOG, "ab")
    child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--run"], cwd=ROOT, stdout=log, stderr=log,
                             stdin=subprocess.DEVNULL, creationflags=0x00000008 | 0x00000200 | 0x00004000)  # DETACHED · NEW_GROUP · BELOW_NORMAL
    PID.write_text(str(child.pid))
    print(f"book relay: started pid={child.pid}")
    return 0


def teardown() -> int:
    pid = current_pid()
    if pid:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        print(f"book relay: stopped pid={pid}")
    PID.unlink(missing_ok=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--run", action="store_true")
    g.add_argument("--ensure", action="store_true")
    g.add_argument("--teardown", action="store_true")
    g.add_argument("--status", action="store_true")
    a = ap.parse_args()
    if a.run:
        asyncio.run(run())
        return 0
    if a.ensure:
        return ensure()
    if a.teardown:
        return teardown()
    print(json.dumps({"pid": current_pid(), "files": {p.stem: round(time.time() - p.stat().st_mtime, 1) for p in OUT.glob("*.json")} if OUT.exists() else {}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
