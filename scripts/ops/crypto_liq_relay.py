"""Desk liquidation relay — executed liquidation prints → `data/runtime_v3/deskfeed/liq_prints/<SYM>.json`.

Source = OKX public REST `GET /api/v5/public/liquidation-orders` (instType=SWAP, uly=<SYM>-USDT, state=filled),
i.e. OKX USDT-margined perpetual liquidations, NOT Binance. Probe 2026-10-21 (5 min, this host): Binance
`!forceOrder@arr` (raw · combined · per-symbol `@forceOrder`) = 0 frames, Bybit `allLiquidation.<SYM>USDT` =
subscribe ack only, 0 data; OKX REST answered with 100 filled prints per symbol. The v3 engine deliberately does
not ingest liquidations (allowlist), so this is desk-only, like `crypto_book_relay.py`.

Read-only public market data: no key, account, order or signed endpoint (AGENTS §2).
Side: OKX `posSide` = liquidated position side (long|short); without it, order `side` sell = long liquidated.
Notional USD = sz(contracts) × ctVal(coin/contract, from public `/public/instruments`) × bkPx.

Every TICK_S the relay polls each symbol (paginating with `after` until it overlaps the newest print it already
has, at most MAX_PAGES pages), then overwrites one small JSON per symbol (tmp+replace, row z):
  {s, at, source, covered_from, sums:{h1:{long,short,n}, h4, h24}, recent:[last 30], big:[≥ $100k in 24h]}
The 24h ring is kept in memory and persisted to `liq_prints/_ring.json` every RING_SAVE_S (pruned to 24h and
≤ MAX_PER_SYM prints per symbol ≈ ≤ 3 MB worst case), so a restart keeps the 24h sums. On start, symbols without
ring coverage are backfilled from OKX history (pagination) up to 24h.
Lifecycle follows the desk server: `crypto_surface.py --ensure/--teardown` call `--ensure/--teardown`.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "runtime_v3" / "deskfeed" / "liq_prints"
RING = OUT / "_ring.json"
PID = ROOT / "data" / "runtime_v3" / "deskfeed" / "liq_relay.pid"
LOG = ROOT / "logs" / "crypto_liq_relay.log"
SYMS = ["BTC", "ETH", "SOL", "XRP", "BNB"]
SOURCE = "okx"
SOURCE_NOTE = "OKX USDT 무기한 청산 체결(바이낸스 아님 — 이 호스트는 바이낸스 forceOrder 프레임 0)"
API = "https://www.okx.com/api/v5/public"
HORIZON_MS = 24 * 3600 * 1000
WINDOWS = {"h1": 3600 * 1000, "h4": 4 * 3600 * 1000, "h24": HORIZON_MS}
BIG_USD = 100_000.0
RECENT_N = 30
BIG_N = 60
MAX_PER_SYM = 12_000  # count bound: ~50 B/print × 5 symbols → ≤ ~3 MB ring file
MAX_PAGES = 40  # 100 prints/page; steady state needs 1, a cold 24h backfill of BTC ≈ 6-15
TICK_S = 5.0
RING_SAVE_S = 30.0
HTTP_TIMEOUT_S = 15

# A print = [t_ms, side("long"|"short"), price, qty_coin, notional_usd] (compact for the ring file).


def parse_okx_detail(detail: dict, ct_val: float) -> list | None:
    """One OKX `details` row → print, or None when malformed."""
    try:
        t = int(detail.get("ts") or detail.get("time"))
        px = float(detail["bkPx"])
        qty = float(detail["sz"]) * ct_val
    except (KeyError, TypeError, ValueError):
        return None
    side = detail.get("posSide")
    if side not in ("long", "short"):
        side = {"sell": "long", "buy": "short"}.get(detail.get("side"))
    if side is None or not (t > 0 and px > 0 and qty > 0) or px != px or qty != qty:
        return None
    return [t, side, px, qty, round(px * qty, 2)]


def print_key(p: list) -> tuple:
    return (p[0], p[1], p[2], p[3])


def merge_prints(existing: list, new: list) -> int:
    """Append prints not already in `existing` (same t/side/px/qty); keeps time order. Returns count added."""
    seen = {print_key(p) for p in existing}
    added = [p for p in new if print_key(p) not in seen and not seen.add(print_key(p))]
    if added:
        existing.extend(added)
        existing.sort(key=lambda p: p[0])
    return len(added)


def prune(prints: list, now_ms: int, horizon_ms: int = HORIZON_MS, max_n: int = MAX_PER_SYM) -> list:
    """Drop prints older than the horizon (or from the future beyond 60 s) and keep the newest `max_n`."""
    lo, hi = now_ms - horizon_ms, now_ms + 60_000
    kept = sorted((p for p in prints if lo < p[0] <= hi), key=lambda p: p[0])
    return kept[-max_n:] if max_n > 0 else []


def as_row(p: list) -> dict:
    return {"t": p[0], "side": p[1], "px": p[2], "qty": round(p[3], 8), "usd": p[4]}


def summarize(prints: list, now_ms: int) -> dict:
    """h1/h4/h24 long/short USD sums + counts, last RECENT_N prints and ≥ BIG_USD prints (newest first)."""
    sums = {k: {"long": 0.0, "short": 0.0, "n": 0} for k in WINDOWS}
    for p in prints:
        age = now_ms - p[0]
        for k, w in WINDOWS.items():
            if -60_000 < age < w:  # small clock skew tolerated
                sums[k][p[1]] += p[4]
                sums[k]["n"] += 1
    for v in sums.values():
        v["long"], v["short"] = round(v["long"], 2), round(v["short"], 2)
    live = [p for p in prints if now_ms - p[0] < HORIZON_MS]
    recent = [as_row(p) for p in reversed(live[-RECENT_N:])]
    big = [as_row(p) for p in reversed([p for p in live if p[4] >= BIG_USD])][:BIG_N]
    return {"sums": sums, "recent": recent, "big": big}


def build_feed(sym: str, prints: list, now_ms: int, covered_from: int | None) -> dict:
    body = summarize(prints, now_ms)
    return {"s": sym, "at": now_ms / 1000.0, "source": SOURCE, "note": SOURCE_NOTE, "unit": "USD",
            "covered_from": covered_from, **body}


def write_atomic(path: Path, obj) -> bool:
    """tmp + replace; a Windows replace refused while the desk server reads the file skips this round."""
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(obj, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, path)
    except PermissionError:
        return False
    return True


def http_json(path: str, params: dict) -> dict:
    url = f"{API}/{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "crypto-desk-liq-relay/1"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
        body = json.load(resp)
    if str(body.get("code")) != "0":
        raise RuntimeError(f"okx code={body.get('code')} msg={str(body.get('msg'))[:80]}")
    return body


def fetch_ct_values() -> dict[str, float]:
    out: dict[str, float] = {}
    for sym in SYMS:
        rows = http_json("instruments", {"instType": "SWAP", "instId": f"{sym}-USDT-SWAP"}).get("data") or []
        val = float(rows[0]["ctVal"]) if rows else 0.0
        if val > 0 and rows[0].get("ctValCcy") == sym:
            out[sym] = val
    return out


def fetch_since(sym: str, ct_val: float, since_ms: int, max_pages: int = MAX_PAGES) -> tuple[list, int | None]:
    """Newest-first pages until a page reaches `since_ms`. Returns (prints, oldest_ts_reached_or_None_if_complete)."""
    prints: list = []
    after: str | None = None
    for _ in range(max_pages):
        params = {"instType": "SWAP", "uly": f"{sym}-USDT", "state": "filled", "limit": "100"}
        if after:
            params["after"] = after
        data = http_json("liquidation-orders", params).get("data") or []
        details = data[0].get("details", []) if data else []
        if not details:
            return prints, None
        page = [p for p in (parse_okx_detail(d, ct_val) for d in details) if p]
        prints.extend(page)
        oldest = min(int(d.get("ts") or 0) for d in details)
        if oldest <= since_ms:
            return prints, None
        after = str(oldest)
        time.sleep(0.12)  # OKX public limit 40 req / 2 s
    return prints, (min(p[0] for p in prints) if prints else None)


def load_ring(now_ms: int) -> tuple[dict, dict]:
    try:
        raw = json.loads(RING.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {s: [] for s in SYMS}, {}
    if raw.get("source") != SOURCE:
        return {s: [] for s in SYMS}, {}
    prints = {s: prune([p for p in raw.get("prints", {}).get(s, []) if isinstance(p, list) and len(p) == 5], now_ms)
              for s in SYMS}
    covered = {s: int(v) for s, v in (raw.get("covered_from") or {}).items() if s in SYMS and isinstance(v, (int, float))}
    return prints, covered


def save_ring(prints: dict, covered: dict, now_ms: int) -> bool:
    return write_atomic(RING, {"v": 1, "source": SOURCE, "saved_at": now_ms, "covered_from": covered, "prints": prints})


def log(msg: str) -> None:
    print(f"{time.strftime('%m-%d %H:%M:%S')} {msg}", flush=True)


def run() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    now_ms = int(time.time() * 1000)
    prints, covered = load_ring(now_ms)
    log(f"start source={SOURCE} ring={ {s: len(v) for s, v in prints.items()} }")
    ct: dict[str, float] = {}
    ct_backoff = 2.0
    while len(ct) < len(SYMS):
        try:
            ct = fetch_ct_values()
            if len(ct) < len(SYMS):
                raise RuntimeError(f"ctVal missing for {sorted(set(SYMS) - set(ct))}")
        except Exception as error:  # noqa: BLE001 — keep retrying, never crash-loop
            log(f"ctVal fetch failed: {type(error).__name__}: {str(error)[:160]}; retry in {ct_backoff:.0f}s")
            time.sleep(ct_backoff)
            ct_backoff = min(120.0, ct_backoff * 2)
    log(f"ctVal {ct}")
    fail: dict[str, int] = {s: 0 for s in SYMS}
    next_try: dict[str, float] = {s: 0.0 for s in SYMS}
    dirty, last_save = False, time.time()
    while True:
        tick = time.time()
        now_ms = int(tick * 1000)
        for sym in SYMS:
            if tick < next_try[sym]:
                continue
            ring = prints[sym]
            since = max(ring[-1][0] if ring else 0, now_ms - HORIZON_MS)
            try:
                got, gap_at = fetch_since(sym, ct[sym], since)
            except Exception as error:  # noqa: BLE001 — per-symbol backoff, log the reason
                fail[sym] += 1
                wait = min(120.0, TICK_S * 2 ** min(fail[sym], 5))
                next_try[sym] = tick + wait
                if fail[sym] in (1, 3) or fail[sym] % 20 == 0:
                    log(f"{sym} poll failed x{fail[sym]}: {type(error).__name__}: {str(error)[:160]}; next in {wait:.0f}s")
                continue
            if fail[sym]:
                log(f"{sym} poll recovered after {fail[sym]} failures")
            fail[sym] = 0
            if gap_at is not None:  # MAX_PAGES did not reach `since`: sums are complete only from gap_at on
                covered[sym] = gap_at
                log(f"{sym} gap: complete coverage restarts at {gap_at}")
            elif sym not in covered:  # first complete backfill of the full horizon
                covered[sym] = now_ms - HORIZON_MS
            if merge_prints(ring, got):
                dirty = True
        for sym in SYMS:
            prints[sym] = prune(prints[sym], now_ms)
            cov = covered.get(sym)
            write_atomic(OUT / f"{sym}.json", build_feed(sym, prints[sym], now_ms, max(cov, now_ms - HORIZON_MS) if cov else None))
        if dirty and time.time() - last_save >= RING_SAVE_S and save_ring(prints, covered, now_ms):
            dirty, last_save = False, time.time()
        time.sleep(max(0.5, TICK_S - (time.time() - tick)))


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
        print(f"liq relay: running pid={pid}")
        return 0
    LOG.parent.mkdir(parents=True, exist_ok=True)
    PID.parent.mkdir(parents=True, exist_ok=True)
    log_file = open(LOG, "ab")
    child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--run"], cwd=ROOT, stdout=log_file, stderr=log_file,
                             stdin=subprocess.DEVNULL, creationflags=0x00000008 | 0x00000200 | 0x00004000)  # DETACHED · NEW_GROUP · BELOW_NORMAL
    PID.write_text(str(child.pid))
    print(f"liq relay: started pid={child.pid}")
    return 0


def teardown() -> int:
    pid = current_pid()
    if pid:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        print(f"liq relay: stopped pid={pid}")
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
        try:
            run()
        except KeyboardInterrupt:
            pass
        return 0
    if a.ensure:
        return ensure()
    if a.teardown:
        return teardown()
    print(json.dumps({"pid": current_pid(), "files": {p.stem: round(time.time() - p.stat().st_mtime, 1)
                                                      for p in OUT.glob("*.json")} if OUT.exists() else {}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
