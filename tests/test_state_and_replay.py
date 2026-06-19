from datetime import datetime, timedelta, timezone

from config.settings import Settings
from engine.infra.backtest import ReplayFrame, SnapshotReplayRunner
from engine.observe.scanner.market_data import StaticMarketDataClient
from engine.infra.state import (
    CooldownStateStore,
    ExposureRecord,
    ExposureStateStore,
    PositionRecord,
    PositionStateStore,
    RegimeStateStore,
)


def test_position_and_exposure_state_round_trip(tmp_path):
    position_store = PositionStateStore(tmp_path / "positions.json")
    exposure_store = ExposureStateStore(tmp_path / "exposures.json")

    position_store.upsert(
        PositionRecord(
            symbol="BTCUSDT",
            side="long",
            quantity=0.1,
            avg_entry=65_000,
            stop_loss=64_000,
        )
    )
    exposure_store.upsert(
        ExposureRecord(
            symbol="BTCUSDT",
            side="long",
            notional_usdt=6_500,
            risk_usdt=100,
            leverage=1,
        )
    )

    assert position_store.load()["BTCUSDT"].avg_entry == 65_000
    assert exposure_store.total_notional() == 6_500
    assert exposure_store.total_risk() == 100

    position_store.remove("BTCUSDT")
    exposure_store.remove("BTCUSDT")

    assert position_store.load() == {}
    assert exposure_store.load() == {}


def test_cooldown_state_expires_by_wall_clock(tmp_path):
    now = datetime(2026, 5, 15, 0, 0, tzinfo=timezone.utc)
    store = CooldownStateStore(tmp_path / "cooldowns.json")

    store.activate("BTCUSDT", reason="three losses", minutes=30, now=now)

    assert store.is_active("BTCUSDT", now=now + timedelta(minutes=29))
    assert not store.is_active("BTCUSDT", now=now + timedelta(minutes=31))


def test_regime_state_enforces_minimum_duration(tmp_path):
    now = datetime(2026, 5, 15, 0, 0, tzinfo=timezone.utc)
    store = RegimeStateStore(tmp_path / "regime.json", min_duration_minutes=15)

    first = store.propose("long_favored", "risk-on", now=now)
    early_flip = store.propose(
        "short_favored",
        "risk-off headline",
        now=now + timedelta(minutes=5),
    )
    later_flip = store.propose(
        "short_favored",
        "risk-off confirmed",
        now=now + timedelta(minutes=16),
    )

    assert first.name == "long_favored"
    assert early_flip.name == "long_favored"
    assert later_flip.name == "short_favored"


def test_replay_runner_uses_live_market_snapshot_schema():
    settings = Settings().validate()
    snapshot = StaticMarketDataClient().get_snapshot("BTCUSDT")
    runner = SnapshotReplayRunner(settings)

    result = runner.run((ReplayFrame(snapshot=snapshot, label="static"),))

    assert result.frames == 1
    assert result.signals == 1
    assert result.signal_symbols == ("BTCUSDT",)
