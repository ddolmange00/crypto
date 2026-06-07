"""tests/test_taker_flow_client.py — A2 taker-flow 클라이언트(선물+현물 klines) 검증. 네트워크 모킹."""
from __future__ import annotations

from unittest.mock import patch

from engine.scanner.taker_flow_client import TakerFlowClient

# kline row: [openTime, o,h,l,c, volume, closeTime, qVol, trades, takerBuyBase, takerBuyQuote, ignore]
def _row(vol, taker_buy):
    return [0, "1", "1", "1", "1", str(vol), 0, "0", 1, str(taker_buy), "0", "0"]


def test_perp_bars_extracts_vol_and_taker_buy():
    c = TakerFlowClient()
    rows = [_row(100.0, 60.0), _row(50.0, 20.0)]
    with patch("urllib.request.urlopen") as m:
        m.return_value.__enter__.return_value.read.return_value = __import__("json").dumps(rows).encode()
        bars = c.get_perp_taker_bars("BTCUSDT", "15m", 2)
    assert bars == [(100.0, 60.0), (50.0, 20.0)]


def test_spot_bars_uses_spot_base():
    c = TakerFlowClient()
    rows = [_row(10.0, 7.0)]
    with patch("urllib.request.urlopen") as m:
        m.return_value.__enter__.return_value.read.return_value = __import__("json").dumps(rows).encode()
        bars = c.get_spot_taker_bars("ETHUSDT", "15m", 1)
    assert bars == [(10.0, 7.0)]


def test_cached_second_call_no_refetch():
    c = TakerFlowClient(cache_ttl_sec=60)
    rows = [_row(100.0, 60.0)]
    with patch("urllib.request.urlopen") as m:
        m.return_value.__enter__.return_value.read.return_value = __import__("json").dumps(rows).encode()
        c.get_perp_taker_bars("BTCUSDT", "15m", 1)
        c.get_perp_taker_bars("BTCUSDT", "15m", 1)
        assert m.call_count == 1  # 두번째는 캐시


def test_fetch_failure_returns_none():
    c = TakerFlowClient()
    with patch("urllib.request.urlopen", side_effect=OSError("net down")):
        assert c.get_perp_taker_bars("BTCUSDT", "15m", 1) is None


def test_malformed_rows_skipped():
    c = TakerFlowClient()
    rows = [_row(100.0, 60.0), [0, "1"], _row(50.0, 20.0)]  # 가운데 손상 row
    with patch("urllib.request.urlopen") as m:
        m.return_value.__enter__.return_value.read.return_value = __import__("json").dumps(rows).encode()
        bars = c.get_perp_taker_bars("BTCUSDT", "15m", 3)
    assert bars == [(100.0, 60.0), (50.0, 20.0)]  # 손상 row 제외
