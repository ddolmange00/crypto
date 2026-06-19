"""tests/test_liquidity_trap_risk.py — Liquidity Trap Risk observe (Phase A2, 2026-06-13).

검증: favorable 방향 반대-liq 자석 거리·경로통과·자석수 + side 부호 + None 가드.
"""
from dataclasses import dataclass

from engine.observe.analysis.liquidity_trap_risk import compute_liquidity_trap_risk


@dataclass
class _C:
    close: float


@dataclass
class _Snap:
    candles_15m: list
    candles_1h: list = None
    candles_5m: list = None


def _flat_candles(price=100.0, n=50):
    return [_C(price) for _ in range(n)]


def test_long_trap_distance_and_path():
    # 평단 100 → short-liq zones at 100×(1+1/lev): 5x=120, 10x=110, 20x=105, 25x=104, 50x=102, 100x=101
    snap = _Snap(candles_15m=_flat_candles(100.0))
    # TP 103 → 나머지 자석 101/102 가 경로(100~103) 안 = in_path True
    r = compute_liquidity_trap_risk("long", 100.0, 103.0, snap)
    assert r is not None
    assert r["liq_trap_distance_pct"] > 0          # 위쪽 자석까지 양수 거리
    assert r["liq_trap_in_path"] is True            # 101(100x) 가 100~103 사이
    assert r["liq_trap_cluster_count"] >= 1


def test_long_trap_tp_below_magnets_not_in_path():
    snap = _Snap(candles_15m=_flat_candles(100.0))
    # TP 100.5 → 가장 가까운 자석 101 보다 아래 = in_path False
    r = compute_liquidity_trap_risk("long", 100.0, 100.5, snap)
    assert r is not None
    assert r["liq_trap_in_path"] is False


def test_short_trap_distance_and_path():
    snap = _Snap(candles_15m=_flat_candles(100.0))
    # short: 아래쪽 long-liq zones at 100×(1-1/lev): 100x=99, 50x=98, 25x=96 ...
    # TP 97 → 자석 98/99 가 경로(97~100) 안 = in_path True
    r = compute_liquidity_trap_risk("short", 100.0, 97.0, snap)
    assert r is not None
    assert r["liq_trap_distance_pct"] > 0
    assert r["liq_trap_in_path"] is True
    assert r["liq_trap_cluster_count"] >= 1


def test_bad_side_none():
    snap = _Snap(candles_15m=_flat_candles(100.0))
    assert compute_liquidity_trap_risk("sideways", 100.0, 103.0, snap) is None


def test_no_candles_none():
    snap = _Snap(candles_15m=[])
    assert compute_liquidity_trap_risk("long", 100.0, 103.0, snap) is None


def test_too_few_candles_none():
    snap = _Snap(candles_15m=_flat_candles(100.0, n=5))   # <10 → estimate None
    assert compute_liquidity_trap_risk("long", 100.0, 103.0, snap) is None


def test_uses_entry_price_not_current(monkeypatch=None):
    """Codex S2: in_path/distance 가 current(closes[-1])가 아닌 *entry_price* 기준.
    candles current=100(magnets 101,102,...), 그러나 limit 진입가 101.5 → 101 자석은 이미 통과."""
    snap = _Snap(candles_15m=_flat_candles(100.0))
    # entry 101.5, tp 101.8 → 다음 자석 102 는 tp 밖 = in_path False (entry 기준)
    r = compute_liquidity_trap_risk("long", 101.5, 101.8, snap)
    assert r is not None
    assert r["liq_trap_in_path"] is False        # entry 기준(102>101.8). current 기준이면 101<101.8=True 였음
    # distance 도 entry(101.5) 기준: (102-101.5)/101.5*100 ≈ 0.49%
    assert r["liq_trap_distance_pct"] < 1.0


def test_falls_back_to_1h_candles():
    snap = _Snap(candles_15m=None, candles_1h=_flat_candles(100.0))
    r = compute_liquidity_trap_risk("long", 100.0, 103.0, snap)
    assert r is not None
