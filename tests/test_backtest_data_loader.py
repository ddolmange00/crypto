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


def test_drop_forming_tail_removes_unclosed_last_bar():
    """#22 IMP-250 parity: 백테 로더도 마지막 미완성(forming) 봉을 drop(라이브 scanner 와 동일).

    비확정 종가를 확정봉처럼 백테/학습루프(param_optimizer→engine_params→live)에 흘리면
    lookahead(§6 경계)이고 라이브(forming drop)와 parity 도 깨진다.
    """
    import time as _time
    from datetime import datetime, timezone
    from engine.observe.scanner.market_data import Candle

    now_ms = int(_time.time() * 1000)
    interval = "1h"
    interval_ms = data_loader._INTERVAL_MS[interval]

    def _c(open_ms: int) -> Candle:
        return Candle(
            timestamp=datetime.fromtimestamp(open_ms / 1000, tz=timezone.utc),
            open=1.0, high=1.0, low=1.0, close=1.0, volume=1.0,
        )

    closed1 = _c(now_ms - 3 * interval_ms)          # 3h 전 open → 닫힘
    closed2 = _c(now_ms - 2 * interval_ms)          # 2h 전 open → 닫힘
    forming = _c(now_ms - interval_ms // 2)         # 30m 전 open(1h interval) → 아직 forming

    out = data_loader._drop_forming_tail([closed1, closed2, forming], interval)
    assert out == [closed1, closed2], "forming 마지막 봉이 drop 되지 않음"

    # 마지막이 이미 닫힌 봉이면 보존(회귀 가드)
    assert data_loader._drop_forming_tail([closed1, closed2], interval) == [closed1, closed2]
    # 빈 입력 안전
    assert data_loader._drop_forming_tail([], interval) == []
