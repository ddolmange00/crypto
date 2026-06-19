"""Phase D — config/universe.py + engine/observe/scanner/universe_builder.py tests."""

from __future__ import annotations

import os
from typing import Optional
from unittest import mock

import pytest

from config.universe import (
    DEFAULT_UNIVERSE,
    EXTENDED_UNIVERSE,
    get_symbol_meta,
    resolve_universe,
)


# ── get_24h_quote_volume (client 메서드, 야간 감사 후속) ─────────────────
def test_client_get_24h_quote_volume_parses_and_caches():
    from engine.observe.scanner.binance_live_client import BinanceLiveClient
    c = BinanceLiveClient()
    calls = {"n": 0}

    def fake_get(path):
        calls["n"] += 1
        return {"quoteVolume": "987654.3"} if "ticker/24hr" in path else None

    c._get = fake_get
    assert c.get_24h_quote_volume("BTCUSDT") == 987654.3
    # 2회차는 캐시 → _get 추가 호출 없음
    assert c.get_24h_quote_volume("BTCUSDT") == 987654.3
    assert calls["n"] == 1


def test_client_get_24h_quote_volume_none_and_bad():
    from engine.observe.scanner.binance_live_client import BinanceLiveClient
    c = BinanceLiveClient()
    c._get = lambda path: None
    assert c.get_24h_quote_volume("X") is None          # _get None
    c._get = lambda path: {"noVol": 1}
    assert c.get_24h_quote_volume("Y") is None           # quoteVolume 키 부재
    c._get = lambda path: {"quoteVolume": "notnum"}
    assert c.get_24h_quote_volume("Z") is None           # 비숫자


def test_fetch_24h_quote_volume_prefers_client_method():
    """미주입 시 build_universe 가 생성한 client 의 get_24h_quote_volume 를 탄다(직접 urllib 아님)."""
    import engine.observe.scanner.universe_builder as ub

    class _FakeClient:
        def __init__(self):
            self.hits = []
        def get_24h_quote_volume(self, symbol):
            self.hits.append(symbol)
            return 5e8

    fc = _FakeClient()
    assert ub.fetch_24h_quote_volume("BTCUSDT", _client=fc) == 5e8
    assert fc.hits == ["BTCUSDT"]   # 직접 urllib 우회, client 메서드 사용 확인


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


# ── build_universe (volume + funding filter) ────────────────────────────

def test_build_universe_volume_filter_skips_low_volume(monkeypatch):
    """24h volume < threshold 면 결과에서 제외."""
    from engine.observe.scanner import universe_builder as ub

    # 모든 호출에 대해 BTCUSDT 만 충분한 volume 반환
    def fake_volume(symbol: str, _client=None) -> Optional[float]:
        if symbol == "BTCUSDT":
            return 5_000_000_000.0  # 충분
        return 50_000_000.0  # threshold 1억 미만

    monkeypatch.setattr(ub, "fetch_24h_quote_volume", fake_volume)
    monkeypatch.setattr(ub, "fetch_funding_rate", lambda *a, **k: 0.0001)

    out = ub.build_universe(
        tier="default",
        min_24h_volume_usdt=100_000_000.0,
        avoid_extreme_funding=True,
        funding_threshold=0.003,
    )
    assert out == ["BTCUSDT"]


def test_build_universe_funding_filter_skips_extreme(monkeypatch):
    """|funding| > threshold 면 제외."""
    from engine.observe.scanner import universe_builder as ub

    monkeypatch.setattr(ub, "fetch_24h_quote_volume", lambda *a, **k: 1e10)

    def fake_funding(symbol, client=None):
        # SOL 만 극단 funding (0.5%) — 제외 대상
        if symbol == "SOLUSDT":
            return 0.005
        return 0.0001

    monkeypatch.setattr(ub, "fetch_funding_rate", fake_funding)

    out = ub.build_universe(
        tier="default",
        min_24h_volume_usdt=0,  # volume 필터 disable
        avoid_extreme_funding=True,
        funding_threshold=0.003,
    )
    assert "SOLUSDT" not in out
    assert "BTCUSDT" in out


def test_build_universe_volume_fetch_failure_skips_symbol(monkeypatch):
    """volume API 실패 → silent skip (해당 symbol 결과 제외)."""
    from engine.observe.scanner import universe_builder as ub

    def fake_volume(symbol, _client=None):
        return None if symbol in ("ADAUSDT", "MATICUSDT") else 1e10

    monkeypatch.setattr(ub, "fetch_24h_quote_volume", fake_volume)
    monkeypatch.setattr(ub, "fetch_funding_rate", lambda *a, **k: 0.0001)

    out = ub.build_universe(
        tier="default",
        min_24h_volume_usdt=100_000_000.0,
        avoid_extreme_funding=False,
    )
    assert "ADAUSDT" not in out
    assert "MATICUSDT" not in out
    assert "BTCUSDT" in out


def test_build_universe_custom_tier(monkeypatch):
    from engine.observe.scanner import universe_builder as ub

    monkeypatch.setattr(ub, "fetch_24h_quote_volume", lambda *a, **k: 1e10)
    monkeypatch.setattr(ub, "fetch_funding_rate", lambda *a, **k: 0.0001)

    out = ub.build_universe(
        tier="custom",
        custom_symbols="BTCUSDT,ETHUSDT",
        min_24h_volume_usdt=0,
        avoid_extreme_funding=False,
    )
    assert out == ["BTCUSDT", "ETHUSDT"]


# ── IMP-080 — Adaptive Volume Gate (percentile mode) ────────────────────

def test_build_universe_percentile_mode_keeps_top_60_pct(monkeypatch):
    """percentile=40 → 상위 60% 통과. 10개 base 중 거래량 하위 4개 제외."""
    from engine.observe.scanner import universe_builder as ub

    # default tier 10 종목 — 거래량 순으로 1e6, 2e6, ..., 10e6 부여
    order = list(__import__("config.universe", fromlist=["DEFAULT_UNIVERSE"]).DEFAULT_UNIVERSE)
    vols = {sym: (i + 1) * 1_000_000.0 for i, sym in enumerate(order)}

    monkeypatch.setattr(ub, "fetch_24h_quote_volume",
                        lambda s, _client=None: vols[s])
    monkeypatch.setattr(ub, "fetch_funding_rate", lambda *a, **k: 0.0001)

    out = ub.build_universe(
        tier="default",
        volume_gate_mode="percentile",
        volume_gate_percentile=40.0,
        avoid_extreme_funding=False,
    )
    # P40 cutoff index = int(10 * 0.4) = 4 → 5번째 작은 값(5e6) 이상 통과
    # 즉 거래량 5e6 이상 6 종목 통과
    assert len(out) == 6
    # 가장 큰 거래량 종목은 항상 포함
    assert order[-1] in out
    # 가장 작은 거래량 종목은 제외
    assert order[0] not in out


def test_build_universe_percentile_mode_default_off(monkeypatch):
    """mode 미지정 시 'absolute' (기존 동작) — 회귀 보호."""
    from engine.observe.scanner import universe_builder as ub

    monkeypatch.delenv("CRYPTO_VOLUME_GATE_MODE", raising=False)
    monkeypatch.setattr(ub, "fetch_24h_quote_volume", lambda s, _client=None: 5e10)
    monkeypatch.setattr(ub, "fetch_funding_rate", lambda *a, **k: 0.0001)

    out = ub.build_universe(
        tier="custom",
        custom_symbols="BTCUSDT,ETHUSDT",
        min_24h_volume_usdt=100_000_000.0,
        avoid_extreme_funding=False,
    )
    assert out == ["BTCUSDT", "ETHUSDT"]


def test_build_universe_percentile_no_data_skips_volume_filter(monkeypatch):
    """모든 volume fetch 실패 → percentile 미적용, funding 등 후속 필터만 적용."""
    from engine.observe.scanner import universe_builder as ub

    monkeypatch.setattr(ub, "fetch_24h_quote_volume", lambda s, _client=None: None)
    monkeypatch.setattr(ub, "fetch_funding_rate", lambda *a, **k: 0.0001)

    out = ub.build_universe(
        tier="custom",
        custom_symbols="BTCUSDT,ETHUSDT",
        volume_gate_mode="percentile",
        volume_gate_percentile=40.0,
        avoid_extreme_funding=False,
    )
    # cutoff 없음 → 모두 통과
    assert out == ["BTCUSDT", "ETHUSDT"]


def test_build_universe_percentile_invalid_mode_falls_back(monkeypatch):
    """알 수 없는 mode → absolute fallback."""
    from engine.observe.scanner import universe_builder as ub

    monkeypatch.setattr(ub, "fetch_24h_quote_volume", lambda s, _client=None: 5e10)
    monkeypatch.setattr(ub, "fetch_funding_rate", lambda *a, **k: 0.0001)

    out = ub.build_universe(
        tier="custom",
        custom_symbols="BTCUSDT",
        volume_gate_mode="xyz_unknown",
        min_24h_volume_usdt=0,
        avoid_extreme_funding=False,
    )
    assert out == ["BTCUSDT"]


def test_build_universe_funding_missing_passes_through(monkeypatch):
    """funding rate fetch 실패 시 해당 symbol 통과 (volume 통과 했으면)."""
    from engine.observe.scanner import universe_builder as ub

    monkeypatch.setattr(ub, "fetch_24h_quote_volume", lambda *a, **k: 1e10)
    monkeypatch.setattr(ub, "fetch_funding_rate", lambda *a, **k: None)

    out = ub.build_universe(
        tier="custom",
        custom_symbols="BTCUSDT,ETHUSDT",
        min_24h_volume_usdt=0,
        avoid_extreme_funding=True,
        funding_threshold=0.003,
    )
    assert out == ["BTCUSDT", "ETHUSDT"]
