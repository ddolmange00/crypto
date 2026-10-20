"""Hyperliquid whale positioning for the desk — `data/runtime_v3/deskfeed/hl_whales.json`.

Desk-only reference panel (not read by the engine). Public read-only sources (AGENTS §2):
  leaderboard   GET  https://stats-data.hyperliquid.xyz/Mainnet/leaderboard   (~39MB, refreshed ≤ every 6h)
  wallet state  POST https://api.hyperliquid.xyz/info {"type":"clearinghouseState","user":addr}  (public info query)
No signing, no /exchange endpoint, no account of ours is involved.

Selection reuses the legacy cohort screen (`auto_trade.market_data.sources.hyperliquid_source.WalletSelectionPolicy`):
whale = account value ≥ min_whale_account_value, recent activity = month volume ≥ min_month_volume, and month
turnover ≤ max_month_turnover (drops market makers — the #1 account by value trades ~600× its equity a month).
Top N by account value. The leaderboard is slimmed to the selection fields before caching (raw 39MB is not kept).

Self-throttled: exits immediately when the existing file's `at` is < 15 min old, so the 5-min feed job may call it.
Never raises; on any failure the previous file is kept.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
import urllib.error
import urllib.request
from email.utils import formatdate
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "00_auto_trade" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "00_auto_trade" / "src"))

from auto_trade.market_data.sources.hyperliquid_source import (  # noqa: E402
    WalletSelectionPolicy,
    WalletState,
    _address,
    _float,
    _windows,
    parse_clearinghouse_state,
    parse_leaderboard,
)

OUT = ROOT / "data" / "runtime_v3" / "deskfeed"
FEED_FILE = OUT / "hl_whales.json"
CACHE_FILE = OUT / "_cache" / "hl_leaderboard_slim.json"
LEADERBOARD_URL = "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"
INFO_URL = "https://api.hyperliquid.xyz/info"  # public read-only info queries only
SYMS = ("BTC", "ETH", "SOL", "XRP", "BNB")
UA = {"User-Agent": "crypto-desk-feed/1"}
FEED_MIN_AGE_S = 15 * 60
CACHE_MAX_AGE_S = 6 * 3600
DEFAULT_N = 40
TOP_K = 30
# HL info: clearinghouseState weight 2 against 1200/min per IP → 600 calls/min; 0.25s spacing = 240/min. # unverified initial
POLL_SPACING_S = 0.25
POLL_TIMEOUT_S = 10
RUN_DEADLINE_S = 50
POLICY = WalletSelectionPolicy()


def log(msg: str) -> None:
    print(f"[hl_whales] {msg}", flush=True)


def write_atomic(path: Path, obj) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return len(data)


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def is_feed_fresh(path: Path, now: float, min_age_s: float = FEED_MIN_AGE_S) -> bool:
    prev = read_json(path)
    at = prev.get("at") if isinstance(prev, dict) else None
    return isinstance(at, (int, float)) and 0 <= now - at < min_age_s


# ── leaderboard (slim cache) ──
def build_slim_rows(payload) -> list[list]:
    """[addr, account_value, month_vlm, week_vlm] for rows that can ever pass the whale screen."""
    out = []
    for row in parse_leaderboard(payload):
        addr = _address(row.get("ethAddress"))
        av = _float(row.get("accountValue"))
        w = _windows(row)
        if addr is None or av is None or av < POLICY.min_whale_account_value or "month" not in w:
            continue
        mv = _float(w["month"].get("vlm"))
        wv = _float(w.get("week", {}).get("vlm"))
        if mv is None:
            continue
        out.append([addr, av, mv, wv or 0.0])
    return out


def fetch_leaderboard(cache: dict | None) -> dict | None:
    """Download (conditional on Last-Modified) and slim. Returns the new cache, or None on failure/unchanged."""
    headers = dict(UA)
    if cache and cache.get("last_modified"):
        headers["If-Modified-Since"] = cache["last_modified"]
    req = urllib.request.Request(LEADERBOARD_URL, headers=headers)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            last_modified = r.headers.get("Last-Modified")
            chunks = []
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                chunks.append(b)
    except urllib.error.HTTPError as e:
        if e.code == 304 and cache:
            log("leaderboard not modified (304)")
            return {**cache, "fetched_at": time.time()}
        log(f"leaderboard HTTP {e.code}")
        return None
    body = b"".join(chunks)
    del chunks
    rows = build_slim_rows(json.loads(body))
    log(f"leaderboard {len(body) / 1e6:.1f}MB → {len(rows)} slim rows in {time.time() - t0:.1f}s")
    return {"fetched_at": time.time(), "last_modified": last_modified or formatdate(usegmt=True), "rows": rows}


def load_cache(now: float) -> dict | None:
    cache = read_json(CACHE_FILE)
    if isinstance(cache, dict) and isinstance(cache.get("rows"), list) and now - cache.get("fetched_at", 0) < CACHE_MAX_AGE_S:
        return cache
    try:
        fresh = fetch_leaderboard(cache if isinstance(cache, dict) else None)
    except Exception as e:  # noqa: BLE001 — a stale cache is still a usable cohort
        log(f"leaderboard fetch failed: {e!r}")
        fresh = None
    if fresh is not None:
        write_atomic(CACHE_FILE, fresh)
        return fresh
    return cache if isinstance(cache, dict) and isinstance(cache.get("rows"), list) else None


def select_wallets(rows: list[list], n: int, policy: WalletSelectionPolicy = POLICY) -> list[str]:
    keep = [r for r in rows
            if r[1] >= policy.min_whale_account_value
            and r[2] >= policy.min_month_volume
            and r[2] / r[1] <= policy.max_month_turnover]
    keep.sort(key=lambda r: (-r[1], r[0]))
    return [r[0] for r in keep[:n]]


# ── wallet states ──
def fetch_wallet_state(addr: str) -> WalletState:
    body = json.dumps({"type": "clearinghouseState", "user": addr}).encode()
    for attempt in range(2):
        req = urllib.request.Request(INFO_URL, data=body, headers={**UA, "Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=POLL_TIMEOUT_S) as r:
                payload = json.load(r)
            return parse_clearinghouse_state(payload, wallet_id=addr, entity_id=addr, address=addr, dex="")
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt == 0:
                time.sleep(2.0)
                continue
            raise
    raise RuntimeError("unreachable")


def fetch_states(addrs: list[str], deadline: float) -> tuple[list[WalletState], int]:
    states, failed = [], 0
    for i, a in enumerate(addrs):
        if time.time() > deadline:
            log(f"deadline reached after {i} wallets")
            failed += len(addrs) - i
            break
        try:
            states.append(fetch_wallet_state(a))
        except Exception as e:  # noqa: BLE001 — one wallet failing must not blank the panel
            failed += 1
            log(f"{a[:6]}…{a[-4:]} failed: {e!r}")
        time.sleep(POLL_SPACING_S)
    return states, failed


# ── aggregation (pure) ──
def addr_short(addr: str) -> str:
    return f"{addr[:6]}…{addr[-4:]}"


def compute_per_symbol(states: list[WalletState], syms=SYMS) -> dict:
    acc = {s: {"long_usd": 0.0, "short_usd": 0.0, "n_long": 0, "n_short": 0, "_lq": 0.0, "_lqe": 0.0, "_sq": 0.0, "_sqe": 0.0, "_max": 0.0} for s in syms}
    for st in states:
        for p in st.positions:
            a = acc.get(p.asset)
            if a is None or p.signed_size == 0:
                continue
            q = abs(p.signed_size)
            a["_max"] = max(a["_max"], p.position_value)
            side = "l" if p.signed_size > 0 else "s"
            if side == "l":
                a["long_usd"] += p.position_value; a["n_long"] += 1
            else:
                a["short_usd"] += p.position_value; a["n_short"] += 1
            if p.entry_price is not None:  # size-weighted average entry = true blended cost basis
                a[f"_{side}q"] += q; a[f"_{side}qe"] += q * p.entry_price
    out = {}
    for s, a in acc.items():
        out[s] = {"long_usd": round(a["long_usd"], 2), "short_usd": round(a["short_usd"], 2), "n_long": a["n_long"], "n_short": a["n_short"],
                  "avg_entry_long": a["_lqe"] / a["_lq"] if a["_lq"] > 0 else None,
                  "avg_entry_short": a["_sqe"] / a["_sq"] if a["_sq"] > 0 else None,
                  "net_usd": round(a["long_usd"] - a["short_usd"], 2),
                  # one wallet often dominates the cohort; the legacy consensus carried this as top1_share
                  "top1_share": round(a["_max"] / tot, 4) if (tot := a["long_usd"] + a["short_usd"]) > 0 else None}
    return out


def build_top(states: list[WalletState], k: int = TOP_K, syms=SYMS) -> list[dict]:
    rows = [{"addr_short": addr_short(st.address), "coin": p.asset, "side": "long" if p.signed_size > 0 else "short",
             "size_usd": round(p.position_value, 2), "entry": p.entry_price, "lev": p.leverage,
             "upnl_usd": None if p.unrealized_pnl is None else round(p.unrealized_pnl, 2), "liq_px": p.liquidation_price}
            for st in states for p in st.positions if p.asset in syms and p.signed_size != 0]
    rows.sort(key=lambda r: -r["size_usd"])
    return rows[:k]


def build_feed(states: list[WalletState], at: float, n_attempted: int) -> dict:
    return {"at": int(at), "n_wallets": len(states), "n_attempted": n_attempted,
            "per_symbol": compute_per_symbol(states), "top": build_top(states),
            "source": "hyperliquid public leaderboard + clearinghouseState (main dex)"}


def write_feed(n: int, force: bool) -> int:
    t0 = time.time()
    if not force and is_feed_fresh(FEED_FILE, t0):
        log("fresh (<15 min), skip")
        return 0
    cache = load_cache(t0)
    if not cache:
        log("no leaderboard available, keeping previous file")
        return 0
    addrs = select_wallets(cache["rows"], n)
    states, failed = fetch_states(addrs, t0 + RUN_DEADLINE_S)
    if not states:
        log(f"0/{len(addrs)} wallets succeeded, keeping previous file")
        return 0
    size = write_atomic(FEED_FILE, build_feed(states, time.time(), len(addrs)))
    log(f"wrote {FEED_FILE.name} {size} bytes: {len(states)}/{len(addrs)} wallets ({failed} failed) in {time.time() - t0:.1f}s")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--once", action="store_true", help="run one refresh (default mode)")
    ap.add_argument("--force", action="store_true", help="ignore the 15-min self-throttle")
    ap.add_argument("--n", type=int, default=DEFAULT_N, help="wallets to poll")
    args = ap.parse_args()
    try:
        return write_feed(args.n, args.force)
    except Exception:  # noqa: BLE001 — desk panel helper must never break its caller
        log("failed, keeping previous file:\n" + traceback.format_exc())
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
