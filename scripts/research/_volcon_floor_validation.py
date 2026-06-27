#!/usr/bin/env python3
"""IMP-251 검증: VolatilityContraction SL floor ON/OFF/frac-grid 백테 비교.

효과 격리: enabled_engines={VolatilityContraction} 단독 → floor 플래그만 토글 →
OFF↔ON 델타 = 순수 floor 효과(다른 엔진 무관).
4지표(PF/MDD/Sharpe/총 P&L) 측정 + frac grid search. 결과로 default ON 여부 결정.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))

from engine.infra.backtest.simulator import BacktestConfig, BacktestSimulator  # noqa: E402
from engine.infra.backtest.metrics import compute_metrics  # noqa: E402

SYMBOL = os.getenv("VC_SYMBOL", "BTCUSDT")
TF = os.getenv("VC_TF", "15m")
YEARS = int(os.getenv("VC_YEARS", "5"))
ENGINES = {"VolatilityContractionSignalEngine"}


def run(label: str, floor_on: bool, frac=None):
    if floor_on:
        os.environ["CRYPTO_VOLCON_SL_FLOOR_ENABLED"] = "1"
        if frac is not None:
            os.environ["CRYPTO_VOLCON_SL_MIN_ATR_FRAC"] = str(frac)
    else:
        os.environ.pop("CRYPTO_VOLCON_SL_FLOOR_ENABLED", None)
        os.environ.pop("CRYPTO_VOLCON_SL_MIN_ATR_FRAC", None)

    cfg = BacktestConfig(
        symbol=SYMBOL, primary_tf=TF, years=YEARS,
        initial_balance=10_000.0, max_risk_per_trade_pct=0.015,
        max_leverage=3, fee_rate=0.0004, min_score=0,
        enabled_engines=ENGINES, apply_alt_gate=True,
    )
    trades = BacktestSimulator().run(cfg)
    m = compute_metrics(trades, cfg.initial_balance)
    print(
        f"{label:<18} | trades {m.total_trades:>4} | WR {m.win_rate * 100:5.1f}% | "
        f"PF {m.profit_factor:6.2f} | MDD {m.max_drawdown_pct:6.2f}% | "
        f"Sharpe {m.sharpe_ratio:6.2f} | P&L {m.total_pnl_usdt:+11.2f} "
        f"({m.total_pnl_pct:+6.2f}%) | expR {m.expectancy_r:+.3f}",
        flush=True,
    )
    return m


if __name__ == "__main__":
    print(f"=== VolatilityContraction SL floor 검증 — {SYMBOL} {TF} {YEARS}y (단독 격리) ===", flush=True)
    print(
        f"{'config':<18} | {'trades':>10} | {'WR':>6} | {'PF':>6} | "
        f"{'MDD':>7} | {'Sharpe':>7} | {'P&L(USDT)':>13} | expR",
        flush=True,
    )
    if os.getenv("VC_SKIP_OFF", "0") not in ("1", "true", "yes"):
        run("floor OFF (base)", False)
    _fracs = [float(x) for x in os.getenv("VC_FRACS", "0.5,0.75,1.0,1.5").split(",") if x.strip()]
    for _frac in _fracs:
        run(f"floor ON f={_frac}", True, _frac)
    print("=== done ===", flush=True)
