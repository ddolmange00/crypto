#!/usr/bin/env python3
"""Collect Phase 4 enriched OI/LSR/funding history for backtests.

This uses public Binance USD-M market-data endpoints only. It writes a local
JSONL cache consumed by the backtest simulator and does not touch .env,
credentials, execution settings, broker state, or order endpoints.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.infra.backtest.enriched_data_loader import cache_path, refresh_enriched_cache


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Collect enriched backtest history")
    parser.add_argument("--symbol", default="BTCUSDT", help="Futures symbol, e.g. BTCUSDT")
    parser.add_argument("--period", default="15m", help="5m, 15m, 30m, 1h, 2h, 4h, 6h, 12h, 1d")
    parser.add_argument("--days", type=int, default=29, help="Days to collect. OI/LSR are recent-window endpoints; the collector caps at 29 safe days.")
    parser.add_argument("--dry-run", action="store_true", help="Print target cache and request scope without network calls")
    parser.add_argument("--json", action="store_true", help="Print JSON payload")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    symbol = str(args.symbol or "").upper()
    period = str(args.period or "")
    if args.dry_run:
        payload = {
            "ok": True,
            "dry_run": True,
            "symbol": symbol,
            "period": period,
            "days_requested": args.days,
            "days_effective_cap": min(max(int(args.days), 1), 29),
            "cache_path": str(cache_path(symbol, period)),
            "note": "No network calls were made.",
        }
    else:
        meta = refresh_enriched_cache(symbol, period, days=args.days)
        payload = {"ok": True, "dry_run": False, **meta}

    if args.json or args.dry_run:
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
