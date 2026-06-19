"""IMP-250: LiveMarketDataClient forming(미완료) 마지막 봉 드롭 검증.

라이브 스냅샷에서 진행 중 봉을 드롭해 엔진이 closed 봉으로만 평가(trigger repaint 제거).
limit+1 fetch 후 마지막 드롭으로 봉 수 보존(Elliott _MIN_BARS_15M=100 등 len 가드 보호).
"""
from __future__ import annotations

from datetime import datetime, timedelta

from engine.observe.scanner.market_data import Candle, LiveMarketDataClient

_FORMING_VOL = 999.0  # 마지막(forming) 봉 마커


class _FakeBinance:
    def __init__(self):
        self.calls = []

    def get_candles(self, symbol, interval, limit):
        self.calls.append((symbol, interval, limit))
        t0 = datetime(2026, 1, 1)
        out = [
            Candle(t0 + timedelta(minutes=i), 100.0, 101.0, 99.0, 100.5, 10.0)
            for i in range(limit)
        ]
        if out:  # Binance 가 진행중(forming) 봉을 마지막 원소로 포함하는 것 모사
            f = out[-1]
            out[-1] = Candle(f.timestamp, f.open, f.high, f.low, f.close, _FORMING_VOL)
        return out


def _client():
    # __init__ 우회 (네트워크/yfinance import 없이 _binance 만 주입)
    c = LiveMarketDataClient.__new__(LiveMarketDataClient)
    c._binance = _FakeBinance()
    return c


def test_drop_forming_on_fetches_plus_one_and_drops_last(monkeypatch):
    monkeypatch.setenv("CRYPTO_DROP_FORMING_BAR", "1")
    c = _client()
    out = c._closed_candles("BTCUSDT", "15m", 100)
    assert c._binance.calls[-1] == ("BTCUSDT", "15m", 101)  # limit+1 fetch
    assert len(out) == 100                                  # 봉 수 보존
    assert out[-1].volume == 10.0                           # forming(vol=999) 드롭됨
    assert all(x.volume != _FORMING_VOL for x in out)


def test_drop_forming_off_keeps_last(monkeypatch):
    monkeypatch.setenv("CRYPTO_DROP_FORMING_BAR", "0")
    c = _client()
    out = c._closed_candles("BTCUSDT", "15m", 100)
    assert c._binance.calls[-1] == ("BTCUSDT", "15m", 100)  # +1 안 함
    assert len(out) == 100
    assert out[-1].volume == _FORMING_VOL                   # forming 유지


def test_drop_forming_default_is_on(monkeypatch):
    monkeypatch.delenv("CRYPTO_DROP_FORMING_BAR", raising=False)
    c = _client()
    out = c._closed_candles("ETHUSDT", "1h", 100)
    assert c._binance.calls[-1] == ("ETHUSDT", "1h", 101)   # default ON
    assert out[-1].volume == 10.0


def test_drop_forming_short_data_safe(monkeypatch):
    """fetch 결과가 1개 이하면 드롭하지 않음 (IndexError/빈 리스트 안전)."""
    monkeypatch.setenv("CRYPTO_DROP_FORMING_BAR", "1")
    c = LiveMarketDataClient.__new__(LiveMarketDataClient)

    class _Empty:
        def get_candles(self, s, i, limit):
            return []

    c._binance = _Empty()
    assert c._closed_candles("BTCUSDT", "15m", 100) == []
