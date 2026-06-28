#!/usr/bin/env python3
"""conviction 캘리브레이션 진단 CLI (메타인지 organ · OFFLINE observe-only).

진입 확신(conviction) 점수가 실제 성과(net-R)를 변별/예측하는지, 캘리브레이션돼 있는지를
기존 로그만으로 측정한다(매매로직 무변경). analyze_early_exit.py 류 진단 스크립트.

사용:
    python3 scripts/analyze_confidence_calibration.py
    python3 scripts/analyze_confidence_calibration.py --venue binance_virtual --bins 4
    python3 scripts/analyze_confidence_calibration.py --trade-log data/trade_log.json \
        --decisions data/entry_decisions.jsonl --ts-window-min 30 --price-tol-bps 15

데이터:
    --trade-log   reconstructor 입력(기본 data/trade_log.json) → clean closed net-R cohort
    --decisions   entry_decisions.jsonl(기본 data/entry_decisions.jsonl) → conviction 예측
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# 프로젝트 루트 import 경로
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.entry_decision_codec import decode_record  # noqa: E402  E: 슬림 context 복원
from engine.learn.review.confidence_calibration import (  # noqa: E402
    build_opener_decision_ids,
    calibrate,
    format_report,
)
from engine.learn.review.position_reconstructor import build_learning_positions  # noqa: E402


def _load_trades(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return data.get("trades", data.get("log", []))
    return []


def _load_decisions(path: Path) -> list[dict]:
    out: list[dict] = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = decode_record(json.loads(line))
            except (json.JSONDecodeError, ValueError):
                continue
            if isinstance(d, dict):
                out.append(d)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="conviction 캘리브레이션 진단 (OFFLINE)")
    ap.add_argument("--trade-log", default=str(Settings.trade_log_path))
    ap.add_argument("--decisions", default=str(Settings.entry_decisions_path))
    ap.add_argument("--venue", default=None, help="paper / binance_virtual (성과 혼입 차단)")
    ap.add_argument("--bins", type=int, default=3, help="reliability bin 수")
    ap.add_argument("--ts-window-min", type=float, default=30.0,
                    help="퍼지조인 ts 인과창 lookback(분; decision→체결 최대 선행)")
    ap.add_argument("--price-tol-bps", type=float, default=15.0,
                    help="퍼지조인 entry_price 허용오차(bps)")
    ap.add_argument("--keep-zero-conviction", action="store_true",
                    help="conviction≤0(미산출 sentinel) 포함(기본 제외)")
    args = ap.parse_args(argv)

    tl = Path(args.trade_log)
    dp = Path(args.decisions)
    if not tl.exists():
        print(f"[ERR] trade-log 없음: {tl}", file=sys.stderr)
        return 2
    if not dp.exists():
        print(f"[ERR] decisions 없음: {dp}", file=sys.stderr)
        return 2

    trades = _load_trades(tl)
    decisions = _load_decisions(dp)
    positions = build_learning_positions(trades, venue=args.venue)
    opener_decision_ids = build_opener_decision_ids(trades)

    result = calibrate(
        decisions, positions,
        opener_decision_ids=opener_decision_ids,
        n_bins=args.bins,
        price_tol_frac=args.price_tol_bps / 10000.0,
        ts_lookback_sec=args.ts_window_min * 60.0,
        drop_nonpositive_conviction=not args.keep_zero_conviction,
    )
    print(format_report(result))
    if args.venue:
        print(f"\n(venue 필터: {args.venue})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
