"""B-WOT — wider-of-two(structure, peak-ATR) pure unit pins."""
from __future__ import annotations

import pytest

from trade.execute.base import PositionSide
from trade.levels.stops import (
    compute_atr_peak_trail_candidate,
    compute_structural_trail_candidate,
    compute_wider_of_two_trail_candidate,
    select_wider_of_two_trail,
)


def test_atr_peak_trail_long_short():
    assert compute_atr_peak_trail_candidate(
        is_long=True, peak=110.0, atr=2.0, mult=2.0,
    ) == pytest.approx(106.0)
    assert compute_atr_peak_trail_candidate(
        is_long=False, peak=90.0, atr=2.0, mult=2.0,
    ) == pytest.approx(94.0)
    assert compute_atr_peak_trail_candidate(is_long=True, peak=0, atr=1, mult=2) is None
    assert compute_atr_peak_trail_candidate(is_long=True, peak=100, atr=-1, mult=2) is None


def test_select_wider_of_two_long_prefers_lower_sl():
    # long: lower SL = more room
    assert select_wider_of_two_trail(
        is_long=True, structural=100.0, atr_cand=98.0,
    ) == pytest.approx(98.0)
    assert select_wider_of_two_trail(
        is_long=True, structural=98.0, atr_cand=100.0,
    ) == pytest.approx(98.0)


def test_select_wider_of_two_short_prefers_higher_sl():
    assert select_wider_of_two_trail(
        is_long=False, structural=100.0, atr_cand=102.0,
    ) == pytest.approx(102.0)
    assert select_wider_of_two_trail(
        is_long=False, structural=102.0, atr_cand=100.0,
    ) == pytest.approx(102.0)


def test_select_single_side_backup():
    """구조 불명확 → ATR only · ATR 없음 → 구조 only."""
    assert select_wider_of_two_trail(
        is_long=True, structural=None, atr_cand=99.0,
    ) == pytest.approx(99.0)
    assert select_wider_of_two_trail(
        is_long=True, structural=99.0, atr_cand=None,
    ) == pytest.approx(99.0)
    assert select_wider_of_two_trail(is_long=True, structural=None, atr_cand=None) is None


def test_combined_wot_prevents_tight_structure_over_atr(monkeypatch):
    """구조 스윙이 ATR peak 보다 타이트하면 wider(ATR) 채택 — 조기 flip 완화."""
    monkeypatch.delenv("CRYPTO_STRUCTURAL_STOP_LOOKBACK", raising=False)
    monkeypatch.delenv("CRYPTO_STRUCTURAL_STOP_ATR_BUFFER", raising=False)
    # 스윙 저점 높게(타이트) · peak 는 mark=110 → ATR trail 더 넓음
    pos = type("P", (), {
        "side": PositionSide.LONG,
        "trade_style": "scalp",
        "recent_high": 110.0,
    })()
    _C = type("C", (), {})
    candles = []
    for _ in range(40):
        c = _C()
        c.low = 108.0   # 높은 스윙 → 타이트 structural
        c.high = 111.0
        c.open = c.close = 109.5
        candles.append(c)
    atr = 2.0
    struct = compute_structural_trail_candidate(pos, candles, atr)
    # structural ≈ 108 - 0.25*2 = 107.5
    assert struct is not None and struct > 107.0
    atr_c = compute_atr_peak_trail_candidate(
        is_long=True, peak=110.0, atr=atr, mult=2.0,
    )  # 106.0
    assert atr_c is not None and atr_c < struct
    wot = compute_wider_of_two_trail_candidate(
        pos, candles, atr, mark=110.0, atr_mult=2.0, peak=110.0,
    )
    assert wot == pytest.approx(atr_c)  # wider = ATR backup
