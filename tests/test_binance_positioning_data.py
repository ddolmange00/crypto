"""tests/test_binance_positioning_data.py — A5 top-trader LSR + taker buy/sell 비율.

공개 Binance futures-data 엔드포인트(인증 불필요) 파싱 검증. 실제 스키마(2026-06-07 실측):
  topLongShortPositionRatio → [{symbol, longAccount, longShortRatio, shortAccount, timestamp}]
  takerlongshortRatio       → [{buySellRatio, sellVol, buyVol, timestamp}]
네트워크 없이 _get 을 모킹. 군집(global LSR) vs 상위트레이더(top LSR) 괴리 = crowded-positioning 신호.
"""
from __future__ import annotations

from unittest.mock import patch

from engine.scanner.binance_live_client import BinanceLiveClient

_TOP_LSR_ROW = [{"symbol": "BTCUSDT", "longAccount": "0.5323",
                 "longShortRatio": "1.1383", "shortAccount": "0.4677",
                 "timestamp": 1780773600000}]
_TAKER_ROW = [{"buySellRatio": "0.6887", "sellVol": "136.7180",
               "buyVol": "94.1540", "timestamp": 1780773300000}]


def test_top_trader_lsr_parses_ratio():
    client = BinanceLiveClient(cache_ttl_seconds=60)
    with patch.object(client, "_get", return_value=_TOP_LSR_ROW):
        assert client.get_top_trader_long_short_ratio("BTCUSDT") == 1.1383


def test_taker_buy_sell_parses_ratio():
    client = BinanceLiveClient(cache_ttl_seconds=60)
    with patch.object(client, "_get", return_value=_TAKER_ROW):
        assert client.get_taker_buy_sell_ratio("BTCUSDT") == 0.6887


def test_taker_fallback_to_volumes_when_ratio_missing():
    """buySellRatio 누락/0 시 buyVol/sellVol 로 폴백 산출."""
    client = BinanceLiveClient(cache_ttl_seconds=60)
    row = [{"sellVol": "200.0", "buyVol": "100.0", "timestamp": 1}]  # ratio 부재
    with patch.object(client, "_get", return_value=row):
        assert client.get_taker_buy_sell_ratio("BTCUSDT") == 0.5  # 100/200


def test_top_lsr_none_on_empty():
    client = BinanceLiveClient(cache_ttl_seconds=60)
    with patch.object(client, "_get", return_value=None):
        assert client.get_top_trader_long_short_ratio("BTCUSDT") is None
    with patch.object(client, "_get", return_value=[]):
        assert client.get_top_trader_long_short_ratio("BTCUSDT") is None


def test_top_lsr_none_on_nonfinite_or_zero():
    client = BinanceLiveClient(cache_ttl_seconds=60)
    with patch.object(client, "_get", return_value=[{"longShortRatio": "0"}]):
        assert client.get_top_trader_long_short_ratio("BTCUSDT") is None
    with patch.object(client, "_get", return_value=[{"longShortRatio": "nan"}]):
        assert client.get_top_trader_long_short_ratio("BTCUSDT") is None


def test_taker_none_on_zero_sell_volume():
    """폴백 분모(sellVol)=0 → None (division-by-zero 방어)."""
    client = BinanceLiveClient(cache_ttl_seconds=60)
    with patch.object(client, "_get", return_value=[{"buyVol": "100.0", "sellVol": "0"}]):
        assert client.get_taker_buy_sell_ratio("BTCUSDT") is None


def test_positioning_methods_cache_second_call():
    """두 번째 호출은 캐시 사용 — _get 1회만 호출."""
    client = BinanceLiveClient(cache_ttl_seconds=60)
    with patch.object(client, "_get", return_value=_TOP_LSR_ROW) as m:
        client.get_top_trader_long_short_ratio("BTCUSDT")
        client.get_top_trader_long_short_ratio("BTCUSDT")
        assert m.call_count == 1
