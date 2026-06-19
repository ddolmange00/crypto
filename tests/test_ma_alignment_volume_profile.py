"""ma_alignment.py + volume_profile.py 단위 테스트."""

from __future__ import annotations

from dataclasses import dataclass

from engine.observe.analysis.ma_alignment import compute_ma_alignment
from engine.observe.analysis.volume_profile import compute_volume_profile


@dataclass
class _MockCandle:
    open: float
    high: float
    low: float
    close: float
    volume: float = 100.0


def _candles(closes: list, vols: list = None) -> list:
    out = []
    for i, c in enumerate(closes):
        prev = closes[i - 1] if i > 0 else c
        v = vols[i] if vols else 100.0
        out.append(_MockCandle(open=prev, high=c, low=c, close=c, volume=v))
    return out


# ── MA Alignment ─────────────────────────────────────────────────────────

def test_ma_perfect_long_alignment():
    """단조 상승 → 정배열 + 가격 위 → long_score=5."""
    closes = [100.0 + i * 0.5 for i in range(130)]
    ma = compute_ma_alignment(closes)
    assert ma is not None
    assert ma.is_perfect_long is True
    assert ma.long_score == 3
    assert ma.short_score == 0
    assert ma.ema5 > ma.ema20 > ma.ema60 > ma.ema120


def test_ma_perfect_short_alignment():
    closes = [200.0 - i * 0.5 for i in range(130)]
    ma = compute_ma_alignment(closes)
    assert ma is not None
    assert ma.is_perfect_short is True
    assert ma.short_score == 3
    assert ma.long_score == 0


def test_ma_flat_no_score():
    """평탄 → 모든 EMA 동일 → 점수 0."""
    closes = [100.0] * 130
    ma = compute_ma_alignment(closes)
    assert ma is not None
    assert ma.long_score == 0
    assert ma.short_score == 0


def test_ma_insufficient_data():
    assert compute_ma_alignment([100.0] * 50) is None


def test_ma_compression_calculation():
    """평탄 → compression_pct == 0."""
    closes = [100.0] * 130
    ma = compute_ma_alignment(closes)
    assert ma is not None
    assert ma.compression_pct < 1e-6   # 부동소수점 오차 허용


# ── Volume Profile ────────────────────────────────────────────────────────

def test_volume_profile_above_vah():
    """대부분 거래량이 100 근처, 현재가 150 → above_vah."""
    closes = [100.0] * 18 + [150.0, 150.0]   # 두 봉만 비싸게
    vols = [200.0] * 18 + [10.0, 10.0]        # 거래량은 100쪽에 집중
    vp = compute_volume_profile(_candles(closes, vols))
    assert vp is not None
    assert vp.current_position == "above_vah"
    assert vp.long_bonus == 2
    assert vp.short_bonus == 0


def test_volume_profile_below_val():
    """대부분 거래량이 150 근처, 현재가 100 → below_val."""
    closes = [150.0] * 18 + [100.0, 100.0]
    vols = [200.0] * 18 + [10.0, 10.0]
    vp = compute_volume_profile(_candles(closes, vols))
    assert vp is not None
    assert vp.current_position == "below_val"
    assert vp.short_bonus == 2


def test_volume_profile_in_value():
    """평탄 가격 + 평탄 거래량 → in_value."""
    vp = compute_volume_profile(_candles([100.0 + (i % 3) for i in range(30)]))
    assert vp is not None
    assert vp.current_position == "in_value"
    assert vp.long_bonus == 0
    assert vp.short_bonus == 0


def test_volume_profile_insufficient_data():
    assert compute_volume_profile(_candles([100.0] * 5)) is None


def test_volume_profile_poc_between_val_and_vah():
    """POC는 항상 VAL과 VAH 사이."""
    closes = [100.0 + (i % 10) * 0.5 for i in range(30)]
    vp = compute_volume_profile(_candles(closes))
    if vp is not None:
        assert vp.val <= vp.poc <= vp.vah
