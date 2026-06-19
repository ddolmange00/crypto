"""tests/test_binance_stale_meta.py — Phase C Binance stale meta 검증."""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from engine.observe.scanner.binance_live_client import (
    BinanceLiveClient,
    compute_staleness_meta,
)


def test_compute_staleness_meta_fresh():
    now = datetime(2026, 5, 23, 12, 0, 0, tzinfo=timezone.utc)
    fresh_ms = int(now.timestamp() * 1000) - 60_000  # 60s ago
    meta = compute_staleness_meta(fresh_ms, now_utc=now)
    assert meta["is_stale"] is False
    assert meta["is_blocked"] is False
    assert meta["age_seconds"] == pytest.approx(60.0, abs=0.5)
    assert meta["as_of_utc"] is not None


def test_compute_staleness_meta_stale_warn():
    now = datetime(2026, 5, 23, 12, 0, 0, tzinfo=timezone.utc)
    # 6분 (warn 300s 초과, block 900s 미만)
    stale_ms = int(now.timestamp() * 1000) - 360_000
    meta = compute_staleness_meta(stale_ms, now_utc=now)
    assert meta["is_stale"] is True
    assert meta["is_blocked"] is False


def test_compute_staleness_meta_blocked():
    now = datetime(2026, 5, 23, 12, 0, 0, tzinfo=timezone.utc)
    # 20분 (block 900s 초과)
    very_old_ms = int(now.timestamp() * 1000) - 1_200_000
    meta = compute_staleness_meta(very_old_ms, now_utc=now)
    assert meta["is_stale"] is True
    assert meta["is_blocked"] is True


def test_compute_staleness_meta_missing_timestamp():
    meta = compute_staleness_meta(None)
    assert meta["age_seconds"] is None
    assert meta["as_of_utc"] is None
    # timestamp 없으면 stale 판정 불가 → False (호출자 책임)
    assert meta["is_stale"] is False
    assert meta["is_blocked"] is False


def test_compute_staleness_meta_invalid_timestamp():
    meta = compute_staleness_meta("not-a-number")
    assert meta["age_seconds"] is None
    assert meta["is_stale"] is False


def test_get_mark_price_with_meta_returns_dict():
    client = BinanceLiveClient()
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    fake_premium = {"markPrice": "50000.5", "time": now_ms, "lastFundingRate": "0.0001"}

    with patch.object(client, "_get_premium_index", return_value=fake_premium):
        result = client.get_mark_price_with_meta("BTCUSDT")

    assert result is not None
    assert result["value"] == pytest.approx(50000.5)
    assert result["symbol"] == "BTCUSDT"
    assert result["is_stale"] is False
    assert result["as_of_utc"] is not None


def test_get_mark_price_with_meta_returns_none_on_failure():
    client = BinanceLiveClient()
    with patch.object(client, "_get_premium_index", return_value=None):
        result = client.get_mark_price_with_meta("BTCUSDT")
    assert result is None


def test_get_premium_index_with_meta():
    client = BinanceLiveClient()
    old_ms = int(datetime.now(timezone.utc).timestamp() * 1000) - 600_000  # 10분 전
    fake = {"markPrice": "50000", "time": old_ms, "lastFundingRate": "0.0001"}
    with patch.object(client, "_get_premium_index", return_value=fake):
        result = client.get_premium_index_with_meta("BTCUSDT")
    assert result is not None
    assert result["is_stale"] is True
    # 10분 = 600s, block 900s 미만이라 not blocked
    assert result["is_blocked"] is False
    assert result["data"] == fake


def test_get_symbol_filters_includes_price_filter_tick_size():
    client = BinanceLiveClient()
    old_cache = dict(BinanceLiveClient._filter_cache)
    BinanceLiveClient._filter_cache.clear()
    fake_exchange_info = {
        "symbols": [
            {
                "symbol": "BTCUSDT",
                "filters": [
                    {
                        "filterType": "LOT_SIZE",
                        "stepSize": "0.001",
                        "minQty": "0.001",
                    },
                    {
                        "filterType": "PRICE_FILTER",
                        "tickSize": "0.10",
                    },
                    {
                        "filterType": "MIN_NOTIONAL",
                        "notional": "5",
                    },
                ],
            }
        ]
    }

    try:
        with patch.object(client, "_get", return_value=fake_exchange_info):
            filters = client.get_symbol_filters("BTCUSDT")
    finally:
        BinanceLiveClient._filter_cache.clear()
        BinanceLiveClient._filter_cache.update(old_cache)

    assert filters["step_size"] == pytest.approx(0.001)
    assert filters["tick_size"] == pytest.approx(0.1)
    assert filters["min_notional"] == pytest.approx(5.0)


def test_env_override_warn_threshold(monkeypatch):
    monkeypatch.setenv("CRYPTO_STALE_PRICE_WARN_SEC", "10")
    now = datetime(2026, 5, 23, 12, 0, 0, tzinfo=timezone.utc)
    ms = int(now.timestamp() * 1000) - 30_000  # 30s ago
    meta = compute_staleness_meta(ms, now_utc=now)
    # 10s warn 임계 → stale
    assert meta["is_stale"] is True
    assert meta["warn_threshold_sec"] == 10
