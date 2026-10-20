"""Liquidation heat map over time (price × time) per symbol for the desk: ``data/runtime_v3/deskfeed/liq/<SYM>.json``.

Producer = ``crypto-runtime liqmap dump`` (rust/crypto-runtime/src/dump/liqmap.rs, map producer 7, PLAN I38-b) run
read-only over the lake (``bars_1m`` · ``open_interest_hist_1m`` · ``positioning_1m``) for the last ``WINDOW_DAYS`` of
*available* lake data, then re-binned onto one fixed price grid so a browser can draw it as a heat map. The engine
read model has no time grid (``LIQ_TIME_GRID`` unsupported: only the current epoch), so this offline dump is the
source. ``D_ESTIMATED``: an estimate of where leveraged positions liquidate, not a liquidation ledger.

Staleness is part of the output: ``lake_end`` = last instant the map read fresh inputs (max ``available_at``),
``inputs_end`` = per-stream lake end from ``data/lake/_manifests/binance_um.json``. Rows after ``lake_end`` (frozen
repeats of the last map) are dropped. Mass of source bins outside the price grid is dropped (``clipped_*`` totals).

``--once``: self-throttled (skips when every output is younger than ``MIN_AGE_S``), runs the dump at below-normal
priority with a per-symbol timeout, atomic writes, never raises out (exit 0; failures printed per symbol).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "runtime_v3" / "deskfeed" / "liq"
LAKE = ROOT / "data" / "lake"
MANIFEST = LAKE / "_manifests" / "binance_um.json"
LEDGER = ROOT / "config" / "v3" / "holdout_ledger.jsonl"
EXES = (ROOT / "rust/target/release/crypto-runtime.exe", ROOT / "rust/target/debug/crypto-runtime.exe")
SYMS = ("BTC", "ETH", "SOL", "XRP", "BNB")
WINDOW_DAYS = 14
DUMP_EVERY_MIN = 60  # the 1H book step the kernel reads
MAX_COLS = 200  # browser heat map budget
MAX_ROWS = 80
SPAN = 0.15  # price half-width around the window's ref-price range (= dump default --span-pct 15)
MIN_AGE_S = 3600
DUMP_TIMEOUT_S = 120
HOUR_US = 3_600_000_000
_BELOW_NORMAL = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)


def write_atomic(path: Path, obj) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return len(data)


def read_inputs_end(manifest: Path = MANIFEST) -> dict[str, dict[str, int]]:
    """symbol → stream → max open time (µs) of the lake series (the staleness the desk shows)."""
    doc = json.loads(manifest.read_text(encoding="utf-8"))
    out: dict[str, dict[str, int]] = {}
    for series in doc.get("series", []):
        if series.get("stream") in ("bars_1m", "open_interest_hist_1m", "positioning_1m") and series.get("max_open_time_us"):
            out.setdefault(series["symbol"], {})[series["stream"]] = int(series["max_open_time_us"])
    return out


def nice_step(raw: float) -> float:
    """Smallest 1·2·2.5·5×10^k ≥ raw."""
    if raw <= 0 or not math.isfinite(raw):
        return 1.0
    k = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if m * k >= raw * (1 - 1e-12):
            return m * k
    return 10 * k


def round_sig(v: float, sig: int = 4):
    if v == 0 or not math.isfinite(v):
        return 0
    r = round(v, sig - 1 - math.floor(math.log10(abs(v))))
    return int(r) if abs(r) >= 1000 else r


def rebin(bins: list, lo: float, step: float, n: int) -> tuple[list[float], list[float], float, float]:
    """Overlap-weighted redistribution of ``[lo_e8, hi_e8, long_e8, short_e8]`` bins onto ``n`` rows of ``step`` USD
    from ``lo``; returns (long, short, clipped_long, clipped_short) in USD (mass is conserved: grid + clipped)."""
    long_, short = [0.0] * n, [0.0] * n
    clip_l = clip_s = 0.0
    hi = lo + step * n
    for b in bins:
        b_lo, b_hi = int(b[0]) / 1e8, int(b[1]) / 1e8
        v_l, v_s = int(b[2]) / 1e8, int(b[3]) / 1e8
        width = b_hi - b_lo
        if width <= 0:
            continue
        inside = 0.0
        first = max(0, int((b_lo - lo) // step))
        last = min(n - 1, int((b_hi - lo) // step))
        for i in range(first, last + 1):
            g0, g1 = lo + i * step, lo + (i + 1) * step
            ov = min(b_hi, g1) - max(b_lo, g0)
            if ov > 0:
                f = ov / width
                long_[i] += v_l * f
                short[i] += v_s * f
                inside += f
        out = max(0.0, 1.0 - inside) if (b_hi > lo and b_lo < hi) else 1.0
        clip_l += v_l * out
        clip_s += v_s * out
    return long_, short, clip_l, clip_s


def build_grid(lines: list[dict], window_days: int = WINDOW_DAYS, max_cols: int = MAX_COLS, max_rows: int = MAX_ROWS,
               span: float = SPAN, step_minutes: int = DUMP_EVERY_MIN) -> dict | None:
    """JSONL rows of ``liqmap dump`` → compact heat-map grid (None when no fresh row)."""
    rows = [r for r in lines if "at_us" in r and r.get("bins") is not None]
    if not rows:
        return None
    lake_end = max(int(r["available_at_us"]) for r in rows)
    rows = sorted((r for r in rows if int(r["at_us"]) <= lake_end + int(step_minutes) * 60_000_000 - 1
                   and int(r["available_at_us"]) >= int(r["at_us"]) - int(step_minutes) * 60_000_000), key=lambda r: r["at_us"])
    rows = [r for r in rows if int(r["at_us"]) > int(rows[-1]["at_us"]) - window_days * 86_400_000_000] if rows else []
    if not rows:
        return None
    refs = [int(r["ref_px_e8"]) / 1e8 for r in rows if r.get("ref_px_e8")]
    if not refs:
        return None
    lo_raw, hi_raw = min(refs) * (1 - span), max(refs) * (1 + span)
    step = nice_step((hi_raw - lo_raw) / max_rows)
    while True:
        price_lo = math.floor(lo_raw / step) * step
        n_rows = math.ceil((hi_raw - price_lo) / step)
        if n_rows <= max_rows:
            break
        step = nice_step(step * 1.0001)
    k = max(1, math.ceil(len(rows) / max_cols))
    times, ref_px, long_cols, short_cols, epochs = [], [], [], [], []
    clip_l = clip_s = 0.0
    for c in range(0, len(rows), k):
        group = rows[c:c + k]
        acc_l, acc_s = [0.0] * n_rows, [0.0] * n_rows
        for r in group:
            gl, gs, cl, cs = rebin(r["bins"], price_lo, step, n_rows)
            acc_l = [a + b for a, b in zip(acc_l, gl)]
            acc_s = [a + b for a, b in zip(acc_s, gs)]
            clip_l += cl / len(group)
            clip_s += cs / len(group)
        last = group[-1]
        times.append(int(last["at_us"]) // 1_000_000)
        ref_px.append(round_sig(int(last["ref_px_e8"]) / 1e8, 6) if last.get("ref_px_e8") else None)
        epochs.append(int(last["epoch_us"]) // 1_000_000)
        long_cols.append([round_sig(v / len(group)) for v in acc_l])
        short_cols.append([round_sig(v / len(group)) for v in acc_s])
    flat = [v for col in long_cols + short_cols for v in col]
    return {
        "lake_end": lake_end // 1_000_000,
        "epoch_end": max(epochs),
        "step_minutes": int(step_minutes) * k,
        "price_lo": round_sig(price_lo, 8),
        "price_hi": round_sig(price_lo + step * n_rows, 8),
        "bin_px": step,
        "times": times,
        "prices": [round_sig(price_lo + (i + 0.5) * step, 8) for i in range(n_rows)],
        "ref_px": ref_px,
        "epochs": epochs,
        "long": long_cols,
        "short": short_cols,
        "max": round_sig(max(flat) if flat else 0),
        "clipped_long": round_sig(clip_l / len(times)),  # mean per column, outside [price_lo, price_hi)
        "clipped_short": round_sig(clip_s / len(times)),
        "unit": "USD notional (estimated, D_ESTIMATED)",
    }


def rfc(us: int) -> str:
    return datetime.fromtimestamp(us / 1e6, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_dump(exe: Path, sym: str, from_us: int, to_us: int, out: Path) -> list[dict]:
    cmd = [str(exe), "liqmap", "dump", "--venue", "binance_um", "--symbol", sym, "--from", rfc(from_us), "--to", rfc(to_us),
           "--out", str(out), "--lake-root", str(LAKE), "--ledger", str(LEDGER), "--every-minutes", str(DUMP_EVERY_MIN)]
    flags = _BELOW_NORMAL if os.name == "nt" else 0
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=DUMP_TIMEOUT_S, creationflags=flags)
    if proc.returncode != 0:
        raise RuntimeError(f"dump rc={proc.returncode}: {(proc.stderr or proc.stdout).strip()[-300:]}")
    with out.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def is_fresh(paths: list[Path], min_age_s: int = MIN_AGE_S) -> bool:
    now = time.time()
    return all(p.exists() and now - p.stat().st_mtime < min_age_s for p in paths)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--once", action="store_true", help="one pass (self-throttled); the only mode")
    ap.add_argument("--force", action="store_true", help="ignore the 60-min throttle")
    args = ap.parse_args(argv)
    if not args.force and is_fresh([OUT / f"{s}.json" for s in SYMS]):
        print("liq heatmap: outputs younger than 60 min, skipped")
        return 0
    exe = next((p for p in EXES if p.exists()), None)
    if exe is None:
        print("liq heatmap: crypto-runtime.exe missing, skipped")
        return 0
    try:
        inputs_end = read_inputs_end()
    except Exception as e:  # noqa: BLE001 — never raise out of a desk job
        print(f"liq heatmap: manifest unreadable ({e}), skipped")
        return 0
    scratch = Path(tempfile.mkdtemp(prefix="liqheat_"))
    t0 = time.time()
    try:
        for sym in SYMS:
            try:
                ends = inputs_end.get(sym, {})
                bars_end = ends.get("bars_1m")
                if not bars_end:
                    print(f"{sym}: no bars_1m in lake manifest")
                    continue
                now_us = int(time.time() * 1e6)
                to_us = min(now_us, bars_end + 2 * HOUR_US) // HOUR_US * HOUR_US
                from_us = to_us - (WINDOW_DAYS + 1) * 86_400_000_000
                t1 = time.time()
                lines = run_dump(exe, sym, from_us, to_us, scratch / f"{sym}.jsonl")
                grid = build_grid(lines)
                if grid is None:
                    print(f"{sym}: dump produced no fresh map row")
                    continue
                grid = {"at": int(time.time()), "symbol": sym, **grid,
                        "inputs_end": {k: v // 1_000_000 for k, v in ends.items()}, "source": "crypto-runtime liqmap dump"}
                size = write_atomic(OUT / f"{sym}.json", grid)
                print(f"{sym}: {len(grid['times'])}x{len(grid['prices'])} lake_end={rfc(grid['lake_end'] * 1_000_000)} "
                      f"{size / 1e3:.0f}KB {time.time() - t1:.1f}s", flush=True)
            except Exception as e:  # noqa: BLE001 — one symbol failing keeps its previous file
                print(f"{sym}: failed, keeping previous: {type(e).__name__}: {e}")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    print(f"liq heatmap done in {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except BaseException as e:  # noqa: BLE001 — never raise out
        print(f"liq heatmap: unexpected {type(e).__name__}: {e}")
        raise SystemExit(0)
