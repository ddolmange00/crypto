"""Phase 4 A/B shadow preset runtime hook tests."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from engine.learn.review import shadow_preset_runtime as spr
from engine.learn.review import shadow_runner as sr
from engine.observe.scanner.market_data import Candle, MarketSnapshot
from engine.decide.signal.trend_pullback import TradeSignal


def _snapshot(symbol: str = "BTCUSDT") -> MarketSnapshot:
    now = datetime.now(timezone.utc)
    candles = [
        Candle(now, 100.0, 101.0, 99.0, 100.0, 1000.0),
        Candle(now, 100.0, 102.0, 99.5, 101.0, 1200.0),
    ]
    return MarketSnapshot(
        symbol=symbol,
        mark_price=101.0,
        funding_rate=0.0,
        candles_15m=candles,
        candles_1h=candles,
        long_short_ratio=1.0,
        open_interest_change_pct=0.0,
        liquidation_usdt=0.0,
    )


def _signal(score: int = 80) -> TradeSignal:
    return TradeSignal(
        symbol="BTCUSDT",
        side="long",
        entry_price=101.0,
        stop_loss=99.0,
        take_profit_1=104.0,
        take_profit_2=108.0,
        reason="unit shadow signal",
        analysis_score=score,
        analysis_verdict="shadow ok",
        engine_name="FakeShadowEngine",
    )


class _Engine:
    def __init__(self, signal):
        self._signal = signal

    def evaluate(self, _snapshot):
        return self._signal


def test_shadow_preset_config_default_off(monkeypatch):
    monkeypatch.delenv("CRYPTO_AB_SHADOW_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_AB_SHADOW_PRESETS", raising=False)

    cfg = spr.load_shadow_preset_config()

    assert cfg.enabled is False
    assert cfg.presets == ()


def test_shadow_preset_config_validates_known_presets(monkeypatch):
    monkeypatch.setenv("CRYPTO_AB_SHADOW_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AB_SHADOW_PRESETS", "BREAKOUT_LAB,UNKNOWN,BREAKOUT_LAB")
    monkeypatch.setenv("CRYPTO_AB_SHADOW_MIN_SCORE", "70")

    cfg = spr.load_shadow_preset_config()

    assert cfg.enabled is True
    assert cfg.presets == ("BREAKOUT_LAB",)
    assert cfg.min_score == 70


def test_run_shadow_preset_logs_gate_passed_signal(tmp_path, monkeypatch):
    monkeypatch.setattr(sr, "_SHADOW_PATH", tmp_path / "shadow.jsonl")
    monkeypatch.setattr(
        spr,
        "evaluate_alt_gate",
        lambda *_args, **_kwargs: SimpleNamespace(passed=True, block_reason="", tier="btc"),
    )
    cfg = spr.ShadowPresetConfig(
        enabled=True,
        presets=("BREAKOUT_LAB",),
        min_score=70,
        horizon_min=30,
        dedup_min=30,
    )

    result = spr.run_shadow_presets_for_snapshot(
        _snapshot(),
        config=cfg,
        engine_resolver=lambda _preset: [_Engine(_signal(82))],
        active_preset="TRIPLE_CROWN",
        btc_snapshot=_snapshot(),
    )

    assert result[0]["status"] == "logged"
    rows = sr._read_all()
    assert len(rows) == 1
    row = rows[0]
    assert row["shadow_kind"] == "ab_preset"
    assert row["preset_name"] == "BREAKOUT_LAB"
    assert row["source"] == "ab_shadow_preset"
    assert row["stop_loss"] == 99.0
    assert row["take_profit_1"] == 104.0
    assert row["horizon_min"] == 30
    assert row["engine_name"] == "FakeShadowEngine"
    assert row["context_meta"]["funding_rate"] == 0.0
    assert row["context_meta"]["open_interest_change_pct"] == 0.0
    assert row["context_meta"]["long_short_ratio"] == 1.0


def test_run_shadow_preset_skips_active_preset(tmp_path, monkeypatch):
    monkeypatch.setattr(sr, "_SHADOW_PATH", tmp_path / "shadow.jsonl")
    cfg = spr.ShadowPresetConfig(enabled=True, presets=("BREAKOUT_LAB",))

    result = spr.run_shadow_presets_for_snapshot(
        _snapshot(),
        config=cfg,
        engine_resolver=lambda _preset: [_Engine(_signal(82))],
        active_preset="BREAKOUT_LAB",
        btc_snapshot=_snapshot(),
    )

    assert result == [{"preset": "BREAKOUT_LAB", "status": "skipped_active_preset"}]
    assert sr.compute_summary()["n_total"] == 0


def test_run_shadow_preset_blocks_when_alt_gate_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(sr, "_SHADOW_PATH", tmp_path / "shadow.jsonl")
    monkeypatch.setattr(
        spr,
        "evaluate_alt_gate",
        lambda *_args, **_kwargs: SimpleNamespace(passed=False, block_reason="small_alt_vol_gate", tier="small_alt"),
    )
    cfg = spr.ShadowPresetConfig(enabled=True, presets=("BREAKOUT_LAB",), min_score=70)

    result = spr.run_shadow_presets_for_snapshot(
        _snapshot("DOGEUSDT"),
        config=cfg,
        engine_resolver=lambda _preset: [_Engine(_signal(82))],
        active_preset="TRIPLE_CROWN",
        btc_snapshot=_snapshot(),
    )

    assert result[0]["status"] == "gate_blocked"
    assert sr.compute_summary()["n_total"] == 0


def test_shadow_only_candidate_engines_are_forced_on(monkeypatch):
    monkeypatch.delenv("CRYPTO_DONCHIAN_VOLUME_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_CROWDED_SQUEEZE_ENABLED", raising=False)

    breakout_engines = spr.shadow_only_engines_for_preset("BREAKOUT_LAB")
    squeeze_engines = spr.shadow_only_engines_for_preset("SQUEEZE_LAB")

    assert [type(engine).__name__ for engine in breakout_engines] == [
        "DonchianVolumeBreakoutSignalEngine",
        "SessionRangeBreakoutSignalEngine",
    ]
    assert all(engine._is_enabled() for engine in breakout_engines)
    crowded = [engine for engine in squeeze_engines if type(engine).__name__ == "CrowdedSqueezeSignalEngine"][0]
    assert crowded._is_enabled() is True
