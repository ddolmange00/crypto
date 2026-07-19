"""2026-07-16: zone funnel 강제귀속 폐기 — maybe_enqueue 는 own-level 유일 경로."""
from __future__ import annotations

from types import SimpleNamespace

import trade.strategy.scenario.pipeline as pipe


def test_maybe_enqueue_requires_signal_no_zone_funnel(monkeypatch):
    """signal 없으면 zone funnel 재구성 금지 → block (build_zone 호출 0)."""
    called = {"zone": 0, "own": 0}

    def _zone(*_a, **_k):
        called["zone"] += 1
        raise AssertionError("build_zone_scenario must not be used for live enqueue")

    def _own(*_a, **_k):
        called["own"] += 1
        return None

    monkeypatch.setattr(
        "trade.strategy.scenario.zone_scenario.build_zone_scenario", _zone, raising=False,
    )
    # import path used inside maybe_enqueue
    import trade.strategy.scenario.zone_scenario as zs
    monkeypatch.setattr(zs, "build_zone_scenario", _zone)
    monkeypatch.setattr(zs, "build_ownlevel_scenario", _own)
    monkeypatch.setattr(pipe, "is_scenario_entry_enabled", lambda: True)

    snap = SimpleNamespace(symbol="BTCUSDT", mark_price=100.0)
    out = pipe.maybe_enqueue_scenario(snap, "long", "TrendPullback", trade_style="swing")
    assert out is None
    assert called["own"] == 0
    assert called["zone"] == 0


def test_maybe_enqueue_uses_ownlevel_not_zone(monkeypatch):
    captured = {}

    def _own(signal, snapshot, **kwargs):
        captured["entry"] = float(signal.entry_price)
        captured["sl"] = float(signal.stop_loss)
        captured["tp"] = float(signal.take_profit_1)
        captured["engine"] = signal.engine_name
        return None  # stop before disk enqueue

    def _zone(*_a, **_k):
        raise AssertionError("zone funnel must not run")

    import trade.strategy.scenario.zone_scenario as zs
    monkeypatch.setattr(zs, "build_ownlevel_scenario", _own)
    monkeypatch.setattr(zs, "build_zone_scenario", _zone)
    monkeypatch.setattr(pipe, "is_scenario_entry_enabled", lambda: True)

    snap = SimpleNamespace(symbol="ETHUSDT", mark_price=2000.0)
    sig = SimpleNamespace(
        side="long", entry_price=2000.0, stop_loss=1980.0, take_profit_1=2060.0,
        trade_style="swing", engine_name="TrendPullback", strategy_id="A_pullback_swing",
    )
    pipe.maybe_enqueue_scenario(
        snap, "long", "TrendPullback", trade_style="swing", signal=sig,
    )
    assert captured["entry"] == 2000.0
    assert captured["sl"] == 1980.0
    assert captured["tp"] == 2060.0
    assert captured["engine"] == "TrendPullback"
