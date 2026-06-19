"""IMP-064b: get_stats_by_engine — per-engine PF/WR/P&L aggregation."""
from __future__ import annotations

import json

import pytest

from engine.learn.review import trade_logger as tl


@pytest.fixture
def isolated_log(tmp_path, monkeypatch):
    """Point trade_logger at a fresh JSON file for the duration of one test."""
    log_path = str(tmp_path / "trade_log.json")
    monkeypatch.setattr(tl, "LOG_PATH", log_path, raising=False)
    monkeypatch.setattr(tl, "_LOG_PATH", log_path, raising=False)
    # Some versions cache via internal _load(); writing a fresh empty list is safest.
    from pathlib import Path
    Path(log_path).write_text("[]")
    return log_path


def _open_long(symbol, price, sl, signal):
    return tl.log_trade(
        symbol=symbol, side="BUY", direction="LONG",
        qty=1.0, price=price, stop_loss=sl, signal=signal,
    )


def _close_long(symbol, price, signal=""):
    return tl.log_trade(
        symbol=symbol, side="SELL", direction="LONG",
        qty=1.0, price=price, signal=signal,
    )


def test_empty_log_returns_empty_dict(isolated_log):
    assert tl.get_stats_by_engine() == {}


def test_single_winning_pair_by_engine(isolated_log):
    _open_long("BTCUSDT", 100.0, 98.0, signal="EngineA")
    _close_long("BTCUSDT", 110.0)
    out = tl.get_stats_by_engine()
    assert "EngineA" in out
    s = out["EngineA"]
    assert s["n_closed"] == 1
    assert s["wins"] == 1
    assert s["losses"] == 0
    assert s["win_rate"] == 100.0
    assert s["total_pnl_pct"] > 0
    assert s["avg_r"] is not None and s["avg_r"] > 0
    assert s["profit_factor"] is None  # no losses → undefined


def test_mixed_engines_separated(isolated_log):
    # EngineA: 2 wins, 1 loss
    _open_long("BTCUSDT", 100.0, 98.0, signal="EngineA"); _close_long("BTCUSDT", 110.0)
    _open_long("BTCUSDT", 100.0, 98.0, signal="EngineA"); _close_long("BTCUSDT", 105.0)
    _open_long("BTCUSDT", 100.0, 98.0, signal="EngineA"); _close_long("BTCUSDT", 95.0)
    # EngineB: 1 loss
    _open_long("ETHUSDT", 200.0, 190.0, signal="EngineB"); _close_long("ETHUSDT", 180.0)

    out = tl.get_stats_by_engine()
    assert set(out.keys()) == {"EngineA", "EngineB"}

    a = out["EngineA"]
    assert a["n_closed"] == 3
    assert a["wins"] == 2
    assert a["losses"] == 1
    assert a["win_rate"] == pytest.approx(66.7, abs=0.1)
    assert a["profit_factor"] is not None and a["profit_factor"] > 0

    b = out["EngineB"]
    assert b["n_closed"] == 1
    assert b["wins"] == 0
    # gross_loss>0 with zero gross_profit → PF=0.0 (well-defined, not None).
    assert b["profit_factor"] == 0.0


def test_unknown_bucket_for_missing_signal(isolated_log):
    _open_long("BTCUSDT", 100.0, 98.0, signal="")
    _close_long("BTCUSDT", 105.0)
    out = tl.get_stats_by_engine()
    assert "unknown" in out
    assert out["unknown"]["n_closed"] == 1


def test_imp305_partial_full_merged_single_trade(isolated_log):
    """IMP-305: partial+full 청산이 1거래로 집계 (구버그=2거래)."""
    _open_long("BTCUSDT", 100.0, 95.0, signal="EngX")
    # partial 0.5 (win) + full 0.5 (loss) — 1포지션
    tl.log_trade(symbol="BTCUSDT", side="SELL", direction="LONG", qty=0.5, price=110.0,
                 note="partial_close")
    tl.log_trade(symbol="BTCUSDT", side="SELL", direction="LONG", qty=0.5, price=98.0,
                 note="full_close")
    out = tl.get_stats_by_engine()
    assert "EngX" in out
    assert out["EngX"]["n_closed"] == 1   # 구버그였으면 2
