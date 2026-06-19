"""백테 per-regime×side breakdown 리포트 + ClosedTrade.regime 하위호환 검증 (2026-06-07).

목적: IMP-091 데이터게이트 — regime별 long/short edge 를 오프라인 측정하는 리포트 분해.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from engine.infra.backtest.metrics import compute_metrics
from engine.infra.backtest.report import print_report
from engine.infra.backtest.simulator import BacktestConfig, ClosedTrade

_BASE = datetime(2026, 1, 1)


def _t(i: int, side: str, regime: str, pnl_r: float) -> ClosedTrade:
    return ClosedTrade(
        entry_time=_BASE + timedelta(hours=i),
        exit_time=_BASE + timedelta(hours=i, minutes=30),
        side=side, entry_price=100.0, exit_price=101.0, quantity=1.0,
        pnl_usdt=pnl_r * 10.0, pnl_r=pnl_r,
        exit_reason="tp1" if pnl_r > 0 else "sl", engine_id="Breakdown",
        analysis_score=70, regime=regime,
    )


def test_regime_side_breakdown_renders(capsys):
    """(regime, side) 코호트별 분해가 출력되고 win/loss 코호트가 분리 집계된다."""
    trades = [
        _t(0, "short", "on", -1.0), _t(1, "short", "on", -1.0),        # on/short: 2 loss
        _t(2, "short", "neutral", +2.0), _t(3, "short", "neutral", +1.0),  # neutral/short: 2 win
        _t(4, "long", "on", +1.5),                                      # on/long: 1 win
    ]
    cfg = BacktestConfig(symbol="BTCUSDT", primary_tf="1h")
    print_report(compute_metrics(trades, cfg.initial_balance), cfg, trades)
    out = capsys.readouterr().out
    assert "Regime × side breakdown" in out
    # 데이터 행 파싱(헤더 'long/short' 오매칭 방지 — 토큰 위치 기준).
    by = {}
    for l in out.splitlines():
        p = l.split()
        if len(p) >= 7 and p[0] in ("on", "off", "neutral") and p[1] in ("long", "short"):
            by[(p[0], p[1])] = p
    assert ("on", "short") in by and ("neutral", "short") in by
    assert by[("on", "short")][-1].startswith("-")     # on/short 2 loss → 음수 P&L
    assert by[("neutral", "short")][-1].startswith("+")  # neutral/short 2 win → 양수 P&L
    assert by[("on", "short")][2] == "2"                # n=2


def test_closedtrade_regime_defaults_neutral():
    """regime 미지정 ClosedTrade 는 neutral 기본(기존 생성자 무변경 — 하위호환)."""
    t = ClosedTrade(
        entry_time=_BASE, exit_time=_BASE, side="long", entry_price=1.0, exit_price=1.0,
        quantity=1.0, pnl_usdt=0.0, pnl_r=0.0, exit_reason="sl", engine_id="X", analysis_score=0,
    )
    assert t.regime == "neutral"
