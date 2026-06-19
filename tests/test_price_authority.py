"""S1-4 price SSOT — trigger/valuation venue authority 검증.

주인님 관측: testnet 가격이 mainnet 과 괴리·위아래 튐 → testnet 기준 trigger/valuation 위험.
→ mainnet_public(기본) authority 에선 testnet WS 를 trigger/valuation 에 쓰지 않음(mainnet REST).
"""
from __future__ import annotations

import time

import bot


def test_price_authority_default_mainnet(monkeypatch):
    monkeypatch.delenv("CRYPTO_PRICE_AUTHORITY", raising=False)
    assert bot._price_authority() == "mainnet_public"


def test_price_authority_binance_virtual(monkeypatch):
    monkeypatch.setenv("CRYPTO_PRICE_AUTHORITY", "binance_virtual")
    assert bot._price_authority() == "binance_virtual"


def test_ws_trigger_disabled_under_mainnet(monkeypatch):
    """mainnet_public: testnet WS 가격 괴리·튐 위험 → trigger 는 mainnet REST(WS 미사용)."""
    monkeypatch.setenv("CRYPTO_PRICE_AUTHORITY", "mainnet_public")
    monkeypatch.setenv("CRYPTO_WS_PRICE_ENABLED", "1")
    assert bot._ws_price_for_monitor_enabled() is False


def test_ws_trigger_enabled_under_binance_virtual(monkeypatch):
    monkeypatch.setenv("CRYPTO_PRICE_AUTHORITY", "binance_virtual")
    monkeypatch.setenv("CRYPTO_WS_PRICE_ENABLED", "1")
    assert bot._ws_price_for_monitor_enabled() is True


def test_ws_trigger_disabled_when_flag_off(monkeypatch):
    monkeypatch.setenv("CRYPTO_PRICE_AUTHORITY", "binance_virtual")
    monkeypatch.setenv("CRYPTO_WS_PRICE_ENABLED", "0")
    assert bot._ws_price_for_monitor_enabled() is False


def test_valuation_skips_testnet_ws_under_mainnet(monkeypatch):
    """핵심: mainnet authority 면 _get_valuation_price 가 testnet WS(get_recent_trades)를
    호출하지 않는다(cross-authority fallback 금지). REST(mainnet)로만."""
    monkeypatch.setenv("CRYPTO_PRICE_AUTHORITY", "mainnet_public")
    monkeypatch.setenv("CRYPTO_VALUATION_USE_LAST", "1")

    class _WS:
        called = False

        def get_recent_trades(self, s, n):
            _WS.called = True
            return [type("T", (), {"price": 999.0, "ts_ms": time.time() * 1000})()]

        def get_mark_price(self, s):
            _WS.called = True
            return 999.0

    monkeypatch.setattr(bot._state, "ws_client", _WS())
    # REST(mainnet) 네트워크 차단 — None 반환
    monkeypatch.setattr(
        "engine.observe.scanner.binance_live_client.BinanceLiveClient.get_last_price",
        lambda self, s: None,
    )
    monkeypatch.setattr(
        "engine.observe.scanner.binance_live_client.BinanceLiveClient.get_mark_price",
        lambda self, s: None,
    )
    bot._get_valuation_price("BTCUSDT")
    assert _WS.called is False  # mainnet authority → testnet WS 미호출(핵심)


def test_valuation_uses_testnet_ws_under_binance_virtual(monkeypatch):
    """대조: binance_virtual authority 면 testnet WS 우선 사용(IMP-295 경로 유지)."""
    monkeypatch.setenv("CRYPTO_PRICE_AUTHORITY", "binance_virtual")
    monkeypatch.setenv("CRYPTO_VALUATION_USE_LAST", "1")
    monkeypatch.setenv("CRYPTO_VALUATION_WS_MAX_AGE_SEC", "15")

    class _WS:
        def get_recent_trades(self, s, n):
            return [type("T", (), {"price": 999.0, "ts_ms": time.time() * 1000})()]

    monkeypatch.setattr(bot._state, "ws_client", _WS())
    px = bot._get_valuation_price("BTCUSDT")
    assert px == 999.0  # testnet WS 체결가 사용


def test_ws_trigger_enabled_under_hybrid(monkeypatch):
    """S1-C: hybrid 도 testnet WS 좌표 사용(체결 정합 + divergent 필터는 H2/H3 별도)."""
    monkeypatch.setenv("CRYPTO_PRICE_AUTHORITY", "hybrid")
    monkeypatch.setenv("CRYPTO_WS_PRICE_ENABLED", "1")
    assert bot._ws_price_for_monitor_enabled() is True


def test_valuation_uses_testnet_ws_under_hybrid(monkeypatch):
    """S1-C: hybrid valuation 도 testnet WS 우선(mark=testnet 좌표)."""
    monkeypatch.setenv("CRYPTO_PRICE_AUTHORITY", "hybrid")
    monkeypatch.setenv("CRYPTO_VALUATION_USE_LAST", "1")
    monkeypatch.setenv("CRYPTO_VALUATION_WS_MAX_AGE_SEC", "15")

    class _WS:
        def get_recent_trades(self, s, n):
            return [type("T", (), {"price": 999.0, "ts_ms": time.time() * 1000})()]

    monkeypatch.setattr(bot._state, "ws_client", _WS())
    assert bot._get_valuation_price("BTCUSDT") == 999.0
