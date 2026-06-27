"""CLI: Paper monitoring 안전장치 평가 (IMP-034 안전장치 2).

총괄 directive c55c32a7 (2026-05-18) 명시 안전장치를 일일 1회 실행하여
SOL_CROWN 등 paper 운영 중인 프리셋의 안전 상태를 점검.

사용:
    python3 scripts/check_preset_safety.py --symbol SOLUSDT
    python3 scripts/check_preset_safety.py --symbol SOLUSDT --json
    python3 scripts/check_preset_safety.py --all-symbols   # SYMBOLS env 전부 평가

종료 코드:
    0: OK
    1: INSUFFICIENT_DATA (정상, 데이터 누적 대기)
    2: STOP (트리거 발동 — 운영 종료/조정 검토 필요)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

# 프로젝트 루트 sys.path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.manage.monitor.preset_safety import evaluate_preset_safety, SafetyVerdict


def _emit(verdict: SafetyVerdict, symbol: str, json_out: bool) -> int:
    if json_out:
        payload = {"symbol": symbol, **asdict(verdict)}
        print(json.dumps(payload, ensure_ascii=False))
    else:
        icon = {"OK": "✅", "WARN": "⚠️", "STOP": "🛑", "INSUFFICIENT_DATA": "⏳"}.get(
            verdict.status, "?"
        )
        print(f"{icon} [{symbol}] {verdict.status}: {verdict.reason}")
        if verdict.triggered_rules:
            print(f"   트리거: {', '.join(verdict.triggered_rules)}")
        m = verdict.metrics
        print(
            f"   30d 거래={m.get('trade_count_30d')}건, "
            f"7d 거래={m.get('trade_count_7d')}건, "
            f"Sharpe_30d={m.get('sharpe_30d')}, "
            f"누적 P&L_7d={m.get('cumulative_loss_7d_pct'):.2f}%"
        )

    if verdict.status == "STOP":
        return 2
    if verdict.status == "INSUFFICIENT_DATA":
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Paper preset 안전장치 평가")
    parser.add_argument("--symbol", help="평가할 심볼 (예: SOLUSDT)")
    parser.add_argument("--all-symbols", action="store_true",
                        help="SYMBOLS env 변수의 모든 심볼 평가")
    parser.add_argument("--json", action="store_true", help="JSON 출력")
    args = parser.parse_args()

    if not args.symbol and not args.all_symbols:
        parser.error("--symbol 또는 --all-symbols 필요")

    if args.all_symbols:
        symbols_raw = os.getenv("SYMBOLS", "BTCUSDT,ETHUSDT")
        symbols = [s.strip().upper() for s in symbols_raw.split(",") if s.strip()]
    else:
        symbols = [args.symbol.upper()]

    worst_code = 0
    for sym in symbols:
        v = evaluate_preset_safety(sym)
        code = _emit(v, sym, args.json)
        worst_code = max(worst_code, code)

    return worst_code


if __name__ == "__main__":
    sys.exit(main())
