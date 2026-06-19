"""IMP-274 — cross-symbol relative strength + sector strength 단위 테스트."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Tuple

from engine.observe.analysis.relative_strength import (
    compute_relative_strength,
    compute_sector_strength,
    symbol_sector_strength,
)


@dataclass
class _Candle:
    close: float


@dataclass
class _Snap:
    symbol: str
    candles_1h: Tuple[_Candle, ...] = field(default_factory=tuple)


def _series(start: float, end: float, n: int = 30) -> Tuple[_Candle, ...]:
    """n+1 봉 — index 0..n. lookback 24 라면 close[-1]/close[-25]."""
    step = (end - start) / n
    return tuple(_Candle(close=start + step * i) for i in range(n + 1))


def _snap(symbol: str, start: float, end: float, n: int = 30) -> _Snap:
    return _Snap(symbol=symbol, candles_1h=_series(start, end, n))


# ─── relative strength ───────────────────────────────────────────────────

def test_rs_ranks_by_return_desc():
    snaps = [
        _snap("BTCUSDT", 100, 105),   # +5%
        _snap("ETHUSDT", 100, 120),   # +20% (strongest)
        _snap("SOLUSDT", 100, 90),    # -10% (weakest)
    ]
    rs = compute_relative_strength(snaps, lookback=24)
    assert rs["ETHUSDT"].rank == 1
    assert rs["SOLUSDT"].rank == 3
    assert rs["ETHUSDT"].percentile == 100.0
    assert rs["SOLUSDT"].percentile == 0.0
    assert rs["ETHUSDT"].count == 3


def test_rs_vs_btc_and_outperform():
    snaps = [
        _snap("BTCUSDT", 100, 105),   # +5%
        _snap("ETHUSDT", 100, 120),   # +20% > BTC
        _snap("SOLUSDT", 100, 102),   # +2% < BTC
    ]
    rs = compute_relative_strength(snaps, lookback=24)
    assert rs["ETHUSDT"].outperforms_btc is True
    assert rs["ETHUSDT"].vs_btc_pct > 0
    assert rs["SOLUSDT"].outperforms_btc is False
    assert rs["SOLUSDT"].vs_btc_pct < 0


def test_rs_excludes_insufficient_data():
    snaps = [
        _snap("BTCUSDT", 100, 105),
        _Snap(symbol="ETHUSDT", candles_1h=(_Candle(100.0), _Candle(101.0))),  # < lookback+1
    ]
    rs = compute_relative_strength(snaps, lookback=24)
    assert "ETHUSDT" not in rs
    assert "BTCUSDT" in rs


def test_rs_no_btc_falls_back_to_return_sign():
    snaps = [
        _snap("ETHUSDT", 100, 120),   # +20%
        _snap("SOLUSDT", 100, 95),    # -5%
    ]
    rs = compute_relative_strength(snaps, lookback=24)
    assert rs["ETHUSDT"].outperforms_btc is True   # ret>0 fallback
    assert rs["SOLUSDT"].outperforms_btc is False
    assert rs["ETHUSDT"].vs_btc_pct == rs["ETHUSDT"].return_pct


def test_rs_empty_returns_empty():
    assert compute_relative_strength([], lookback=24) == {}
    assert compute_relative_strength([_Snap("BTCUSDT", ())], lookback=24) == {}


def test_rs_single_symbol_percentile_100():
    rs = compute_relative_strength([_snap("BTCUSDT", 100, 110)], lookback=24)
    assert rs["BTCUSDT"].percentile == 100.0
    assert rs["BTCUSDT"].rank == 1


# ─── sector strength ─────────────────────────────────────────────────────

def test_sector_strength_ranks_sectors():
    # layer1: ETH/SOL/BNB ; meme: DOGE ; defi: LINK
    snaps = [
        _snap("ETHUSDT", 100, 110),   # layer1 +10
        _snap("SOLUSDT", 100, 130),   # layer1 +30  → layer1 mean +20
        _snap("DOGEUSDT", 100, 102),  # meme +2
        _snap("LINKUSDT", 100, 150),  # defi +50  (strongest sector)
    ]
    sec = compute_sector_strength(snaps, lookback=24)
    assert sec["defi"].rank == 1
    assert sec["meme"].rank == 3
    assert sec["layer1"].count == 3  # 3 sectors ranked
    assert sec["defi"].percentile == 100.0


def test_sector_strength_excludes_unmapped_symbol():
    snaps = [
        _snap("ETHUSDT", 100, 110),       # layer1
        _snap("UNKNOWNUSDT", 100, 200),   # not in sector_map → excluded
    ]
    sec = compute_sector_strength(snaps, lookback=24)
    assert "layer1" in sec
    assert all(s.sector != "UNKNOWNUSDT" for s in sec.values())


def test_symbol_sector_strength_lookup():
    snaps = [
        _snap("ETHUSDT", 100, 110),
        _snap("LINKUSDT", 100, 150),
    ]
    sec = compute_sector_strength(snaps, lookback=24)
    info = symbol_sector_strength("LINKUSDT", sec)
    assert info is not None and info.sector == "defi"
    assert symbol_sector_strength("NOSUCHUSDT", sec) is None


def test_sector_strength_empty():
    assert compute_sector_strength([], lookback=24) == {}
