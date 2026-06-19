"""Tests for backtest OHLCV cache loading safeguards."""
from __future__ import annotations

import pytest

from engine.infra.backtest import data_loader


def test_local_cache_only_blocks_download_on_cache_miss(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_BACKTEST_LOCAL_CACHE_ONLY", "1")
    monkeypatch.setattr(data_loader, "_CACHE_DIR", tmp_path)

    def _fail_download(*_args, **_kwargs):
        raise AssertionError("download must not run in local-cache-only mode")

    monkeypatch.setattr(data_loader, "_download_candles", _fail_download)

    with pytest.raises(RuntimeError, match="local-cache-only mode blocked"):
        data_loader.load_candles("BTCUSDT", "15m", years=1)
