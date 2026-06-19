"""Phase D — bot.py / main.py universe wire-in smoke tests.

bot.py / main.py 전체 실행은 텔레그램·broker·네트워크 의존이므로,
universe_tier 가 적용될 때 settings.symbols 가 올바르게 재구성되는지만 검증.
"""

from __future__ import annotations

from dataclasses import replace
from typing import List, Optional
from unittest import mock

import pytest

from config.settings import Settings
from engine.observe.scanner import universe_builder as ub


def test_universe_wire_in_replaces_symbols(monkeypatch):
    """bot.py 의 wire-in 로직 (build_universe → settings.symbols 재구성) 시뮬레이션.

    bot.py 의 dataclasses.replace 패턴 그대로 재현.
    """
    settings = Settings(
        universe_tier="default",
        symbols=("BTCUSDT", "ETHUSDT"),  # 초기값
    ).validate()

    # universe_builder 가 충분한 volume 종목 3개만 반환한다고 가정
    monkeypatch.setattr(
        ub, "fetch_24h_quote_volume",
        lambda sym, _client=None: 1e10 if sym in {"BTCUSDT", "ETHUSDT", "SOLUSDT"} else 1e6,
    )
    monkeypatch.setattr(ub, "fetch_funding_rate", lambda *a, **k: 0.0001)

    built = ub.build_universe(
        tier=settings.universe_tier,
        custom_symbols=settings.custom_symbols,
        min_24h_volume_usdt=settings.min_24h_volume_usdt,
    )
    assert set(built) == {"BTCUSDT", "ETHUSDT", "SOLUSDT"}

    # bot.py 와 동일한 replace 패턴
    new_settings = replace(settings, symbols=tuple(built))
    assert new_settings.symbols == tuple(built)
    # 다른 필드는 유지
    assert new_settings.universe_tier == "default"
    assert new_settings.max_concurrent_positions == 5


def test_universe_wire_in_skip_when_tier_none():
    """universe_tier=None 이면 build_universe 호출 안 함 → 기존 symbols 유지."""
    settings = Settings(symbols=("BTCUSDT", "ETHUSDT")).validate()
    assert settings.universe_tier is None
    # 호출하지 않고 그대로 유지
    assert settings.symbols == ("BTCUSDT", "ETHUSDT")


def test_universe_wire_in_empty_keeps_baseline(monkeypatch):
    """build_universe 결과가 비어있으면 baseline 유지 (bot.py 가드)."""
    settings = Settings(
        universe_tier="default",
        symbols=("BTCUSDT", "ETHUSDT"),
    ).validate()

    monkeypatch.setattr(ub, "fetch_24h_quote_volume", lambda *a, **k: None)
    monkeypatch.setattr(ub, "fetch_funding_rate", lambda *a, **k: None)

    built = ub.build_universe(
        tier="default",
        min_24h_volume_usdt=100_000_000,
    )
    assert built == []  # 모두 skip

    # bot.py 패턴: built 가 비어있으면 settings 변경 안 함
    final = replace(settings, symbols=settings.symbols) if not built else replace(
        settings, symbols=tuple(built)
    )
    assert final.symbols == ("BTCUSDT", "ETHUSDT")


def test_settings_env_load_universe(monkeypatch):
    """환경변수 → load_settings → universe_tier / 신규 cap 필드 자동 반영."""
    from config.settings import BINANCE_VIRTUAL_MODE, load_settings

    monkeypatch.setenv("CRYPTO_UNIVERSE_TIER", "extended")
    monkeypatch.setenv("CRYPTO_MAX_CONCURRENT_POSITIONS", "7")
    monkeypatch.setenv("CRYPTO_MAX_SINGLE_SYMBOL_PCT", "0.25")
    monkeypatch.setenv("CRYPTO_CORRELATION_BLOCK_THRESHOLD", "0.75")

    s = load_settings(mode=BINANCE_VIRTUAL_MODE)
    assert s.universe_tier == "extended"
    assert s.max_concurrent_positions == 7
    assert s.max_single_symbol_pct == 0.25
    assert s.correlation_block_threshold == 0.75


def test_settings_env_custom_symbols(monkeypatch):
    from config.settings import BINANCE_VIRTUAL_MODE, load_settings

    monkeypatch.setenv("CRYPTO_UNIVERSE_TIER", "custom")
    monkeypatch.setenv("CRYPTO_CUSTOM_SYMBOLS", "BTCUSDT,ETHUSDT,SOLUSDT")

    s = load_settings(mode=BINANCE_VIRTUAL_MODE)
    assert s.universe_tier == "custom"
    assert s.custom_symbols == "BTCUSDT,ETHUSDT,SOLUSDT"
