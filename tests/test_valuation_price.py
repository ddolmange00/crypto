"""IMP-295: valuation 가격 SSOT — lastPrice 우선 + markPrice fallback 검증.

PnL/DD/reverse-exit 평가가 testnet garbage markPrice 대신 lastPrice 를 쓰도록.
"""
from __future__ import annotations

import time
import types

import pytest

import bot


class _Trade:
    def __init__(self, price, ts_ms=None):
        self.price = price
        # 기본: 방금 체결(fresh). 명시 시 그 값.
        self.ts_ms = ts_ms if ts_ms is not None else time.time() * 1000.0


class _WS:
    def __init__(self, recent=None, mark=None):
        self._recent = recent or []
        self._mark = mark

    def get_recent_trades(self, symbol, limit=1):
        return self._recent[-limit:]

    def get_mark_price(self, symbol):
        return self._mark


@pytest.fixture(autouse=True)
def _reset_ws(monkeypatch):
    # _state.ws_client 기본 None
    monkeypatch.setattr(bot._state, "ws_client", None, raising=False)
    # S1-4: 이 파일은 IMP-295 WS(testnet) valuation 경로 검증 → authority=binance_virtual.
    # mainnet_public authority(WS skip → mainnet REST)는 test_price_authority.py 가 커버.
    monkeypatch.setenv("CRYPTO_PRICE_AUTHORITY", "binance_virtual")
    yield


def _patch_live(monkeypatch, last=None, mark=None):
    class _Live:
        def get_last_price(self, s):
            return last

        def get_mark_price(self, s):
            return mark

    import engine.observe.scanner.binance_live_client as blc
    monkeypatch.setattr(blc, "BinanceLiveClient", _Live)


def test_prefers_ws_last_trade(monkeypatch):
    monkeypatch.setenv("CRYPTO_VALUATION_USE_LAST", "1")
    monkeypatch.setattr(bot._state, "ws_client", _WS(recent=[_Trade(100.0), _Trade(712.0)]))
    assert bot._get_valuation_price("BNBUSDT") == pytest.approx(712.0)


def test_falls_back_to_rest_last_when_no_ws(monkeypatch):
    monkeypatch.setenv("CRYPTO_VALUATION_USE_LAST", "1")
    _patch_live(monkeypatch, last=713.5, mark=999.0)
    assert bot._get_valuation_price("BNBUSDT") == pytest.approx(713.5)


def test_falls_back_to_mark_when_no_last(monkeypatch):
    monkeypatch.setenv("CRYPTO_VALUATION_USE_LAST", "1")
    # ws 없음, REST lastPrice None → markPrice fallback
    _patch_live(monkeypatch, last=None, mark=716.0)
    assert bot._get_valuation_price("BNBUSDT") == pytest.approx(716.0)


def test_flag_off_uses_markprice_legacy(monkeypatch):
    monkeypatch.setenv("CRYPTO_VALUATION_USE_LAST", "0")
    # flag OFF → _get_mark_price 경로 (ws mark 우선)
    monkeypatch.setattr(bot._state, "ws_client", _WS(recent=[_Trade(712.0)], mark=716.0))
    assert bot._get_valuation_price("BNBUSDT") == pytest.approx(716.0)


def test_returns_none_when_all_unavailable(monkeypatch):
    monkeypatch.setenv("CRYPTO_VALUATION_USE_LAST", "1")
    _patch_live(monkeypatch, last=None, mark=None)
    assert bot._get_valuation_price("BNBUSDT") is None


def test_stale_ws_trade_rejected_falls_to_rest(monkeypatch):
    """IMP-295 S1: ts_ms 오래된 WS 체결가는 거부 → REST lastPrice 로."""
    monkeypatch.setenv("CRYPTO_VALUATION_USE_LAST", "1")
    monkeypatch.setenv("CRYPTO_VALUATION_WS_MAX_AGE_SEC", "15")
    stale_ms = (time.time() - 120) * 1000.0  # 2분 전 = stale
    monkeypatch.setattr(bot._state, "ws_client", _WS(recent=[_Trade(999.0, ts_ms=stale_ms)]))
    _patch_live(monkeypatch, last=713.0, mark=716.0)
    # stale WS 999 거부 → REST 713
    assert bot._get_valuation_price("BNBUSDT") == pytest.approx(713.0)


def test_no_mark_fallback_returns_none_for_dd(monkeypatch):
    """IMP-295 S1: allow_mark_fallback=False (DD-kill 입력) → lastPrice 없으면 None (mark garbage 차단)."""
    monkeypatch.setenv("CRYPTO_VALUATION_USE_LAST", "1")
    _patch_live(monkeypatch, last=None, mark=716.0)  # mark 있어도
    assert bot._get_valuation_price("BNBUSDT", allow_mark_fallback=False) is None
    # 기본(True)이면 mark fallback
    assert bot._get_valuation_price("BNBUSDT", allow_mark_fallback=True) == pytest.approx(716.0)
