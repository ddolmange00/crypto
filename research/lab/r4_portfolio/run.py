"""R4 CLI: trade stream -> B0 combine -> 5 analyses -> report."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from research.lab.r4_portfolio.baseline import run_baseline
from research.lab.r4_portfolio.report import build_report, format_report
from research.lab.r4_portfolio.trade_stream import load_trades


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trades", required=True)
    ap.add_argument("--cash", type=float, default=10_000.0)
    ap.add_argument("--rule", default="B0")
    args = ap.parse_args()
    trades = load_trades(args.trades)
    result = run_baseline(trades, args.cash, args.rule)
    print(format_report(build_report(trades, result)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
