"""Phase D — config/universe.py tests.

원래 engine/observe/scanner/universe_builder.py(client·build_universe) 테스트를 겸했으나
V2 트리 purge(2026-07-20 `5dbc104`)로 scanner 의존 12종은 은퇴하고, 살아있는 config.universe
(resolve_universe·get_symbol_meta·tier dispatch) 검증 7종만 보존한다.
"""

from __future__ import annotations

import pytest

from config.universe import (
    DEFAULT_UNIVERSE,
    EXTENDED_UNIVERSE,
    get_symbol_meta,
    resolve_universe,
)


# ── resolve_universe (tier dispatch) ────────────────────────────────────

def test_resolve_universe_default_returns_ten():
    syms = resolve_universe("default")
    assert syms == DEFAULT_UNIVERSE
    assert len(syms) == 10
    assert "BTCUSDT" in syms and "ETHUSDT" in syms


def test_resolve_universe_extended_returns_fifteen():
    syms = resolve_universe("extended")
    assert syms == EXTENDED_UNIVERSE
    assert len(syms) == 15
    # Default 10개를 부분집합으로 포함
    assert set(DEFAULT_UNIVERSE).issubset(set(syms))


def test_resolve_universe_custom_override():
    syms = resolve_universe("custom", custom_symbols="BTCUSDT,ETHUSDT,SOLUSDT")
    assert syms == ("BTCUSDT", "ETHUSDT", "SOLUSDT")


def test_resolve_universe_custom_empty_raises():
    with pytest.raises(ValueError):
        resolve_universe("custom", custom_symbols="")
    with pytest.raises(ValueError):
        resolve_universe("custom", custom_symbols=None)


def test_resolve_universe_unknown_tier_raises():
    with pytest.raises(ValueError):
        resolve_universe("garbage")


def test_get_symbol_meta_known():
    meta = get_symbol_meta("BTCUSDT")
    assert meta is not None
    assert meta.symbol == "BTCUSDT"
    assert meta.leverage_max >= 50
    assert meta.min_notional >= 5.0


def test_get_symbol_meta_unknown_returns_none():
    assert get_symbol_meta("DOESNOTEXISTUSDT") is None
