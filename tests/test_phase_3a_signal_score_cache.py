"""Phase 3-A signal-score cache tests."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import inspect

import bot
from engine.learn.ai_native.signal_score_cache import (
    SignalScoreCache,
    get_signal_pressure_detail,
    get_signal_pressure,
    record_signal_candidates,
    reset_signal_score_cache,
)


@dataclass(frozen=True)
class _Signal:
    symbol: str
    side: str
    analysis_score: int
    engine_name: str = "test"


def test_cache_returns_same_and_opposite_scores_for_position_side():
    cache = SignalScoreCache()
    now = datetime(2026, 5, 25, 3, 0, tzinfo=timezone.utc)

    updated = cache.record_candidates(
        [
            _Signal("BTCUSDT", "long", 82, "long_a"),
            _Signal("BTCUSDT", "long", 75, "long_b"),
            _Signal("BTCUSDT", "short", 91, "short_a"),
        ],
        now=now,
        ttl_seconds=60,
    )

    assert updated == 2
    assert cache.get_pressure("btcusdt", "LONG", now=now) == (82, 91)
    assert cache.get_pressure("BTCUSDT", "short", now=now) == (91, 82)


def test_cache_drops_stale_scores_to_none():
    cache = SignalScoreCache()
    now = datetime(2026, 5, 25, 3, 0, tzinfo=timezone.utc)
    cache.record_candidates([_Signal("ETHUSDT", "short", 77)], now=now, ttl_seconds=10)

    stale_now = now + timedelta(seconds=11)

    assert cache.get_pressure("ETHUSDT", "long", now=stale_now) == (None, None)


def test_cache_returns_freshness_age_for_llm_context():
    cache = SignalScoreCache()
    now = datetime(2026, 5, 25, 3, 0, tzinfo=timezone.utc)
    cache.record_candidates([_Signal("BNBUSDT", "short", 74)], now=now, ttl_seconds=60)

    pressure = cache.get_pressure_detail(
        "BNBUSDT",
        "long",
        now=now + timedelta(seconds=7),
    )

    assert pressure.same_dir_signal_score is None
    assert pressure.opposite_signal_score == 74
    assert pressure.opposite_signal_age_sec == 7


def test_cache_ignores_invalid_symbol_or_side_and_clamps_score():
    cache = SignalScoreCache()
    now = datetime(2026, 5, 25, 3, 0, tzinfo=timezone.utc)

    updated = cache.record_candidates(
        [
            _Signal("", "long", 80),
            _Signal("SOLUSDT", "flat", 80),
            _Signal("SOLUSDT", "short", 150),
        ],
        now=now,
        ttl_seconds=60,
    )

    assert updated == 1
    assert cache.get_pressure("SOLUSDT", "long", now=now) == (None, 100)


def test_default_cache_wrapper_used_by_bot_helpers():
    reset_signal_score_cache()
    try:
        record_signal_candidates([_Signal("XRPUSDT", "long", 83)])

        assert get_signal_pressure("XRPUSDT", "short")[1] == 83
        assert get_signal_pressure_detail("XRPUSDT", "short").opposite_signal_score == 83
        assert bot._lookup_ai_native_signal_scores("XRPUSDT", "short")[1] == 83
    finally:
        reset_signal_score_cache()


def test_bot_scan_and_ws_paths_record_signal_scores():
    scan_source = inspect.getsource(bot._run_scan_once_impl)
    ws_source = inspect.getsource(bot._ws_kline_consumer)

    assert "_record_ai_native_signal_scores(candidates)" in scan_source
    assert "_record_ai_native_signal_scores([signal])" in ws_source


def test_bot_position_hook_passes_cached_scores_to_orchestrator():
    source = inspect.getsource(bot._monitor_loop)

    assert "_lookup_ai_native_signal_scores" in source
    assert "same_dir_signal_score=_same_score" in source
    assert "opposite_signal_score=_opp_score" in source
    assert "same_dir_signal_age_sec=_same_age" in source
    assert "opposite_signal_age_sec=_opp_age" in source
