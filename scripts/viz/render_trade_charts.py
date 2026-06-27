#!/usr/bin/env python3
"""Per-trade candlestick chart renderer (read-only) — CRYPTO_PROJECT.

For each trade in a daily retro pack (scripts/daily_retro_pack.py output), fetch
the candles spanning entry->exit (mainnet PUBLIC klines GET, read-only/allowed)
and render a mplfinance candlestick PNG annotated with:
  - entry / stop-loss / take-profit lines (so "why these levels" is visible)
  - support/resistance from engine.observe.analysis.key_levels (recomputed as-of entry,
    no lookahead)
  - entry & exit time markers

Saves reports/daily_review/<date>/charts/<opener_id>.png and a charts_index.json.
Read-only: no orders, no risk, no params, no .env. Only public market-data GET
+ writing PNGs under reports/.

Usage:
    python3 scripts/render_trade_charts.py --date YYYY-MM-DD [--only OPENER_ID]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import matplotlib
matplotlib.use("Agg")  # headless
import mplfinance as mpf  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.observe.scanner.binance_live_client import BinanceLiveClient, _INTERVAL_MINUTES  # noqa: E402
from engine.observe.analysis.key_levels import analyze_key_levels  # noqa: E402

KST = timezone(timedelta(hours=9))


def _ms(ts: str):
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        return int(dt.timestamp() * 1000)
    except (ValueError, AttributeError):
        return None


def _interval_for(style, hold_min) -> str:
    if style == "scalp":
        return "5m"
    if style == "swing":
        return "1h"
    if style == "day":
        return "15m"
    if hold_min is None:
        return "15m"
    if hold_min <= 90:
        return "5m"
    if hold_min <= 600:
        return "15m"
    return "1h"


def _candles_to_df(candles):
    rows = {"Open": [], "High": [], "Low": [], "Close": [], "Volume": []}
    idx = []
    for c in candles:
        idx.append(pd.Timestamp(c.timestamp))  # Candle.timestamp is tz-aware UTC datetime
        rows["Open"].append(c.open)
        rows["High"].append(c.high)
        rows["Low"].append(c.low)
        rows["Close"].append(c.close)
        rows["Volume"].append(c.volume)
    df = pd.DataFrame(rows, index=pd.DatetimeIndex(idx))
    try:
        df.index = df.index.tz_convert("Asia/Seoul")
    except Exception:
        pass
    return df


def render_trade(client: BinanceLiveClient, t: dict, out_dir: Path):
    sym = t.get("symbol")
    open_ms, close_ms = _ms(t.get("open_ts")), _ms(t.get("close_ts"))
    if not sym or open_ms is None or close_ms is None:
        return None
    interval = _interval_for(t.get("trade_style"), t.get("hold_min"))
    imin = _INTERVAL_MINUTES.get(interval, 15)
    span_ms = imin * 60_000
    start_ms = open_ms - 40 * span_ms
    end_ms = close_ms + 12 * span_ms
    limit = min(500, int((end_ms - start_ms) / span_ms) + 5)

    candles = client.get_klines_range(sym, interval, start_ms, end_ms, limit=limit)
    if not candles:
        return None
    df = _candles_to_df(candles)
    if df.empty:
        return None

    lo, hi = float(df["Low"].min()), float(df["High"].max())
    prices, colors, styles, widths = [], [], [], []

    def _line(p, color, style, width):
        try:
            p = float(p)
        except (TypeError, ValueError):
            return None
        prices.append(p)
        colors.append(color)
        styles.append(style)
        widths.append(width)
        return p

    # entry / SL / TP — ALWAYS drawn; y-range expands so they are never clipped
    anchors = [p for p in (
        _line(t.get("entry_price"), "#1f77b4", "-", 1.4),     # entry blue
        _line(t.get("stop_loss"), "#d62728", "-", 1.2),       # SL red
        _line(t.get("take_profit_1"), "#2ca02c", "-", 1.1),   # TP1 green
        _line(t.get("take_profit_2"), "#2ca02c", "--", 1.0),  # TP2 green dashed
    ) if p is not None]
    ylo = min([lo] + anchors)
    yhi = max([hi] + anchors)
    ypad = (yhi - ylo) * 0.06 or yhi * 0.01
    ylim = (ylo - ypad, yhi + ypad)

    # support/resistance recomputed as-of entry (no lookahead)
    sr_labels = []
    try:
        d1 = client.get_klines_range(sym, "1d", open_ms - 30 * 86_400_000, open_ms, limit=35)
        h1 = client.get_klines_range(sym, "1h", open_ms - 10 * 86_400_000, open_ms, limit=240)
        if d1:
            rep = analyze_key_levels(float(t.get("entry_price") or df["Close"].iloc[-1]), d1, h1 or None)
            for lv in rep.levels:
                if ylim[0] <= lv.price <= ylim[1] and lv.strength >= 3:
                    _line(lv.price, "#7f7f7f", ":", 0.9)
                    sr_labels.append(f"{lv.level_type}={lv.price:.4g}")
    except Exception:
        pass

    entry_dt = pd.Timestamp(open_ms, unit="ms", tz="UTC").tz_convert("Asia/Seoul")
    exit_dt = pd.Timestamp(close_ms, unit="ms", tz="UTC").tz_convert("Asia/Seoul")

    rnet = t.get("r_multiple_net")
    title = (f"{sym} {t.get('side')} · {t.get('engine')} · {t.get('regime')}\n"
             f"net_R={rnet} · {t.get('exit_reason')} · hold={t.get('hold_min')}m")

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{t.get('opener_id')}.png"
    kwargs = dict(
        type="candle", style="yahoo", volume=True, figratio=(16, 9), figscale=1.1,
        title=title, datetime_format="%m-%d %H:%M", xrotation=15, ylim=ylim,
        vlines=dict(vlines=[entry_dt, exit_dt], colors=["#1f77b4", "#111111"],
                    linestyle="--", linewidths=0.9),
        savefig=dict(fname=str(out_path), dpi=110, bbox_inches="tight"),
    )
    if prices:
        kwargs["hlines"] = dict(hlines=prices, colors=colors, linestyle=styles, linewidths=widths)
    mpf.plot(df, **kwargs)
    return {"opener_id": t.get("opener_id"), "symbol": sym, "interval": interval,
            "chart": str(out_path), "sr_levels": sr_labels}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Render per-trade charts (read-only)")
    ap.add_argument("--date", required=True, help="KST YYYY-MM-DD (must have a pack.json)")
    ap.add_argument("--only", default=None, help="render a single opener_id")
    args = ap.parse_args(argv)

    pack_path = ROOT / "reports" / "daily_review" / args.date / "pack.json"
    if not pack_path.exists():
        print(f"no pack: {pack_path} (run daily_retro_pack.py --date {args.date} first)")
        return 1
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    trades = pack.get("trades", [])
    if args.only:
        trades = [t for t in trades if t.get("opener_id") == args.only]

    client = BinanceLiveClient()
    out_dir = pack_path.parent / "charts"
    index, ok, fail = [], 0, 0
    for t in trades:
        try:
            r = render_trade(client, t, out_dir)
        except Exception as exc:  # one bad trade must not kill the batch
            r = None
            print(f"  ! {t.get('opener_id')} {t.get('symbol')}: {exc}")
        if r:
            index.append(r)
            ok += 1
        else:
            fail += 1
    (pack_path.parent / "charts_index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"charts [{args.date}]: rendered={ok} skipped={fail} -> {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
