#!/usr/bin/env python3
"""Round A review — Wyckoff/AlBrooks 효과 측정.

본 스크립트는 docs/research/review_round_a_backtest.md 작성을 위해
임시로 사용되는 1회성 측정 도구입니다. (코드 수정 금지 — 측정만)
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.infra.backtest import engine_presets
from engine.infra.backtest.engine_presets import PRESETS, resolve_preset
from engine.infra.backtest.metrics import compute_metrics
from engine.infra.backtest.simulator import BacktestConfig, BacktestSimulator

import logging
logging.basicConfig(level=logging.ERROR)

OUT_PATH = Path(__file__).resolve().parents[1] / "reports" / "round_a_review.json"
SIMULATOR = BacktestSimulator()


def _measure(
    symbol: str,
    tf: str,
    enabled,
    label: str,
    meta_on: bool = True,
    years: int = 5,
) -> Dict[str, Any]:
    """단일 백테스트 실행 → 핵심 metrics dict."""
    # AlBrooks meta on/off 토글 (모듈 전역 patch — 다른 동시 실행 없음 가정)
    saved_meta = engine_presets.ALWAYS_ON_META
    try:
        if not meta_on:
            engine_presets.ALWAYS_ON_META = set()
            # simulator도 같은 객체 import 했지만 set() 재할당이라 simulator 모듈 변수 갱신 필요
            import engine.infra.backtest.simulator as sim_mod
            sim_mod.ALWAYS_ON_META = set()
        else:
            import engine.infra.backtest.simulator as sim_mod
            sim_mod.ALWAYS_ON_META = saved_meta

        config = BacktestConfig(
            symbol=symbol,
            primary_tf=tf,
            years=years,
            max_risk_per_trade_pct=0.015,
            max_leverage=3,
            min_score=0,
            enabled_engines=enabled,
        )
        t0 = time.time()
        try:
            trades = SIMULATOR.run(config)
        except Exception as exc:
            return {"label": label, "tf": tf, "symbol": symbol, "error": str(exc)}
        elapsed = time.time() - t0

        if not trades:
            return {
                "label": label, "tf": tf, "symbol": symbol,
                "trades": 0, "wr": None, "pf": None, "pnl_usdt": 0,
                "pnl_pct": 0, "mdd_pct": 0, "sharpe": 0,
                "by_engine": {}, "by_exit": {},
                "elapsed_s": round(elapsed, 1),
            }

        m = compute_metrics(trades, initial_balance=10_000.0)
        pf = m.profit_factor if m.profit_factor != float("inf") else None

        return {
            "label": label, "tf": tf, "symbol": symbol,
            "trades": m.total_trades,
            "wr": round(m.win_rate, 4),
            "pf": round(pf, 3) if pf is not None else None,
            "expectancy_r": round(m.expectancy_r, 4),
            "pnl_usdt": round(m.total_pnl_usdt, 2),
            "pnl_pct": round(m.total_pnl_pct, 3),
            "mdd_pct": round(m.max_drawdown_pct, 3),
            "sharpe": round(m.sharpe_ratio, 3),
            "by_engine": {k: {"win": int(v["win"]), "loss": int(v["loss"]),
                              "pnl": round(v["pnl"], 2)}
                          for k, v in m.trades_by_engine.items()},
            "by_exit": dict(m.trades_by_exit),
            "elapsed_s": round(elapsed, 1),
        }
    finally:
        engine_presets.ALWAYS_ON_META = saved_meta
        import engine.infra.backtest.simulator as sim_mod
        sim_mod.ALWAYS_ON_META = saved_meta


def main():
    results: List[Dict[str, Any]] = []

    SPRING_ONLY = {"WyckoffSpringEngine"}
    UTAD_ONLY = {"WyckoffUTADEngine"}
    SPRING_UTAD = {"WyckoffSpringEngine", "WyckoffUTADEngine"}
    CORE = PRESETS["CORE"]
    TREND_HUNTER = PRESETS["TREND_HUNTER"]
    DIVERGENCE_PACK = PRESETS["DIVERGENCE_PACK"]
    TRAP_HUNTER = PRESETS["TRAP_HUNTER"]

    SYMBOLS = ["BTCUSDT", "ETHUSDT"]
    TFS = ["15m", "1h", "4h", "1d"]

    # 작업 1: Wyckoff TF 탐색 — Spring/UTAD 단독, 두 심볼
    print("=== TASK 1: Wyckoff 단독 TF 매트릭스 ===")
    for sym in SYMBOLS:
        for tf in TFS:
            for label, enabled in [
                ("WYCKOFF_SPRING_ONLY", SPRING_ONLY),
                ("WYCKOFF_UTAD_ONLY", UTAD_ONLY),
            ]:
                r = _measure(sym, tf, enabled, label, meta_on=True)
                print(f"  {sym} {tf:>4} {label:<25} "
                      f"trades={r.get('trades',0):>4} "
                      f"WR={(r.get('wr') or 0)*100:>5.1f}% "
                      f"PF={(r.get('pf') or 0):>5.2f} "
                      f"PnL={r.get('pnl_usdt',0):>+9.2f} "
                      f"({r.get('elapsed_s',0)}s)")
                results.append({"task": "1_wyckoff_tf", **r})

    # 작업 2: TRAP_HUNTER preset 매트릭스
    print("\n=== TASK 2: TRAP_HUNTER preset TF 매트릭스 ===")
    for sym in SYMBOLS:
        for tf in TFS:
            r = _measure(sym, tf, TRAP_HUNTER, "TRAP_HUNTER", meta_on=True)
            print(f"  {sym} {tf:>4} TRAP_HUNTER "
                  f"trades={r.get('trades',0):>4} "
                  f"WR={(r.get('wr') or 0)*100:>5.1f}% "
                  f"PF={(r.get('pf') or 0):>5.2f} "
                  f"PnL={r.get('pnl_usdt',0):>+9.2f}")
            results.append({"task": "2_trap_hunter", **r})

    # 작업 3: AlBrooks 메타 ON vs OFF (BTCUSDT only, 4h+1h)
    print("\n=== TASK 3: AlBrooks 메타 ON vs OFF ===")
    META_PRESETS = [
        ("CORE", CORE),
        ("TREND_HUNTER", TREND_HUNTER),
        ("DIVERGENCE_PACK", DIVERGENCE_PACK),
        ("TRAP_HUNTER", TRAP_HUNTER),
    ]
    for tf in ["1h", "4h"]:
        for pname, pset in META_PRESETS:
            r_on = _measure("BTCUSDT", tf, pset, f"{pname}_META_ON", meta_on=True)
            r_off = _measure("BTCUSDT", tf, pset, f"{pname}_META_OFF", meta_on=False)
            print(f"  BTC {tf:>4} {pname:<18} "
                  f"ON: t={r_on.get('trades',0):>4} PF={(r_on.get('pf') or 0):>4.2f} PnL={r_on.get('pnl_usdt',0):>+9.2f} "
                  f"| OFF: t={r_off.get('trades',0):>4} PF={(r_off.get('pf') or 0):>4.2f} PnL={r_off.get('pnl_usdt',0):>+9.2f}")
            results.append({"task": "3_meta", "tf_label": tf, **r_on})
            results.append({"task": "3_meta", "tf_label": tf, **r_off})

    # 작업 4: ALL preset 회귀 — 1h/4h/1d, BTC
    print("\n=== TASK 4: ALL preset 회귀 (BTC) ===")
    for tf in ["1h", "4h", "1d"]:
        r = _measure("BTCUSDT", tf, None, "ALL", meta_on=True)
        print(f"  BTC {tf:>4} ALL trades={r.get('trades',0)} "
              f"PF={(r.get('pf') or 0):.2f} PnL={r.get('pnl_usdt',0):+.2f}")
        print(f"    by_engine: {r.get('by_engine', {})}")
        results.append({"task": "4_all_regression", **r})

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    print(f"\n저장: {OUT_PATH}")


if __name__ == "__main__":
    main()
