#!/usr/bin/env python3
"""scripts/warmstart_baselines.py — 동적 z baseline 과거-시드 (CrowdFade·SpotPerpCVD 즉시발화).

과거 LSR/CVD 분포로 baseline 을 시드 → 엔진이 라이브 누적(~수시간/일)을 기다리지 않고 즉시
z-score 가동. ⚠️ **지표 분포 시드일 뿐, 거래결과 백테 아님**([[feedback_backtest_vs_testnet]] 무충돌).
엣지 승률·임계는 페이퍼로 검증.

⚠️ **봇 정지 중 실행 권장** — 라이브 봇이 같은 baseline 파일을 쓰므로 race 회피.
  사용: 봇 정지 → python3 scripts/warmstart_baselines.py → 봇 재시작(시드된 baseline 로드).

  python3 scripts/warmstart_baselines.py                    # 기본 심볼(settings)
  python3 scripts/warmstart_baselines.py --symbols BTCUSDT,ETHUSDT
  python3 scripts/warmstart_baselines.py --positioning-only
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

os.chdir(str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.observe.analysis.baseline_warmstart import warmstart_cvd, warmstart_positioning  # noqa: E402


def _default_symbols() -> list:
    """봇 스캔 universe 와 동일하게 — resolve_universe(env tier). 실패 시 settings → BTC/ETH."""
    try:
        from config.universe import resolve_universe
        tier = os.getenv("CRYPTO_UNIVERSE_TIER", "default")
        custom = os.getenv("CRYPTO_CUSTOM_SYMBOLS", "")
        syms = list(resolve_universe(tier=tier, custom_symbols=custom or None) or [])
        if syms:
            return syms
    except Exception:  # noqa: BLE001
        pass
    try:
        from config.settings import load_settings
        return list(getattr(load_settings(), "symbols", []) or []) or ["BTCUSDT", "ETHUSDT"]
    except Exception:  # noqa: BLE001
        return ["BTCUSDT", "ETHUSDT"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="동적 z baseline 과거-시드 (read=Binance public)")
    ap.add_argument("--symbols", default=None, help="쉼표구분 (미지정=settings.symbols)")
    ap.add_argument("--period", default="5m", help="LSR period (positioning)")
    ap.add_argument("--limit", type=int, default=500, help="과거 포인트 수")
    ap.add_argument("--positioning-only", action="store_true")
    ap.add_argument("--cvd-only", action="store_true")
    args = ap.parse_args(argv)

    symbols = ([s.strip().upper() for s in args.symbols.split(",") if s.strip()]
               if args.symbols else _default_symbols())
    print(f"warm-start symbols: {symbols}")

    if not args.cvd_only:
        pos = warmstart_positioning(symbols, period=args.period, limit=args.limit)
        print(f"positioning baseline seeded: {pos}")
    if not args.positioning_only:
        cvd = warmstart_cvd(symbols, limit=args.limit)
        print(f"cvd baseline seeded: {cvd}")
    print("done. 봇 재시작 시 시드된 baseline 로드 → 엔진 즉시 z-score 가동.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
