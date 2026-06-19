from __future__ import annotations

from datetime import datetime, timedelta, timezone

from engine.infra.backtest import simulator as sim_mod
from engine.infra.backtest.enriched_data_loader import EnrichedPoint, EnrichedSeries
from engine.infra.backtest.simulator import BacktestConfig, BacktestSimulator
from engine.observe.scanner.market_data import Candle


_START = datetime(2026, 5, 25, 0, 0, tzinfo=timezone.utc)


def _candles(symbol: str, interval: str, years: int):
    del symbol, years
    minutes = {"15m": 15, "1h": 60, "4h": 240, "1d": 1440}[interval]
    out = []
    for idx in range(130):
        ts = _START + timedelta(minutes=minutes * idx)
        price = 100.0 + idx * 0.1
        out.append(Candle(ts, price, price + 1.0, price - 1.0, price, 1000.0 + idx))
    return out


class _CaptureEngine:
    def __init__(self) -> None:
        self.snapshots = []

    def evaluate(self, snapshot):
        if not self.snapshots:
            self.snapshots.append(snapshot)
        return None


def test_simulator_injects_cached_enriched_point_without_lookahead(monkeypatch):
    monkeypatch.setattr(sim_mod, "load_candles", _candles)
    first_eval_ts = _START + timedelta(minutes=15 * 100)
    series = EnrichedSeries([
        EnrichedPoint(
            first_eval_ts - timedelta(minutes=15),
            funding_rate=-0.0005,
            open_interest_change_pct=2.5,
            long_short_ratio=0.72,
        ),
        EnrichedPoint(
            first_eval_ts + timedelta(minutes=15),
            funding_rate=0.0005,
            open_interest_change_pct=9.9,
            long_short_ratio=1.35,
        ),
    ])
    monkeypatch.setattr(
        sim_mod,
        "load_cached_enriched_points",
        lambda *_args, **_kwargs: series,
    )

    engine = _CaptureEngine()
    simulator = BacktestSimulator()
    simulator._engines = [engine]
    simulator.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m", apply_alt_gate=False))

    assert engine.snapshots
    snap = engine.snapshots[0]
    assert snap.candles_15m[-1].timestamp == first_eval_ts
    assert snap.funding_rate == -0.0005
    assert snap.open_interest_change_pct == 2.5
    assert snap.long_short_ratio == 0.72
    validation = simulator.get_last_enriched_validation()
    assert validation["points_loaded"] == 2
    assert validation["coverage"]["funding_rate"] >= 1
    assert validation["usable"] is True
