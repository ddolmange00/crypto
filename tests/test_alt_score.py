"""알트코인 전용 스코어링 시스템 테스트."""

import pytest
from engine.decide.signal.alt_specific.alt_score import (
    AltSignalResult,
    compute_alt_score,
)
from engine.decide.signal.alt_specific.btc_alignment import get_btc_direction
from engine.decide.signal.alt_specific.sector_map import get_sector


# ---------------------------------------------------------------------------
# compute_alt_score 테스트
# ---------------------------------------------------------------------------


def test_perfect_long_score():
    """모든 축 long 최적 입력 → score 높음, grade A, side long."""
    result = compute_alt_score(
        symbol="SOLUSDT",
        rvol=3.0,               # RVOL 과열 → 만점
        oi_change_pct=8.0,      # OI 큰 폭 증가 + long 정렬
        liquidation_signal="short",  # short 청산 → long reentry 최적
        btc_direction="up",     # BTC 상승 정렬
        side="long",
        funding_rate=-0.0001,   # 약간 음수 → long 유리 (contrarian 방향)
        sector_aligned=True,    # 섹터 동반
        spread_pct=0.0002,      # 0.02% — 유동성 좋음
        tfi=0.8,                # taker buy 강세
    )
    assert isinstance(result, AltSignalResult)
    assert result.total_score >= 70.0, f"Expected score >= 70, got {result.total_score}"
    assert result.grade == "A", f"Expected grade A, got {result.grade}"
    assert result.side == "long"
    assert result.block_entry is False


def test_spread_too_wide_blocks():
    """spread 0.15% → block_entry True."""
    result = compute_alt_score(
        symbol="DOGEUSDT",
        rvol=2.0,
        oi_change_pct=3.0,
        liquidation_signal="short",
        btc_direction="up",
        side="long",
        funding_rate=0.0,
        sector_aligned=True,
        spread_pct=0.0015,      # 0.15% → 블로킹 기준(0.1%) 초과
        tfi=0.5,
    )
    assert result.block_entry is True
    assert "spread_too_wide" in result.block_reason
    assert result.confidence == 0.0


def test_btc_misaligned_low_score_no_longer_blocks():
    """⭐도리#1(2026-07-10 대표님): BTC down + long + score<40 = btc_misalign veto 제거.

    하락장 지지선 롱은 원천차단하지 않고 관측만(major_alt P1b 정합) — 방향=setup 주도.
    btc 정렬은 _score_btc_alignment 소프트 점수로만 반영(hard veto 아님)."""
    result = compute_alt_score(
        symbol="ARBUSDT",
        rvol=0.8,               # 낮은 거래량
        oi_change_pct=-2.0,     # OI 감소 (long과 역방향)
        liquidation_signal="long",  # long 청산 = 하락 압력
        btc_direction="down",   # BTC 하락 역방향
        side="long",
        funding_rate=0.0001,    # 양수 funding (long 과열)
        sector_aligned=False,   # 섹터 비정렬
        spread_pct=0.0006,      # 보통 수준
        tfi=-0.5,               # taker sell 우세
    )
    assert result.block_entry is False           # veto 제거 — 방향으로 더는 차단 안 함
    assert "btc_misaligned" not in result.block_reason
    assert result.total_score < 40.0, f"Expected score < 40, got {result.total_score}"


def test_funding_extreme_same_dir_blocks():
    """펀딩 극단값 + 같은 방향 → block (crowded trade)."""
    # funding_rate = +0.001 (0.1%) → long 과열 → long 진입 차단
    result = compute_alt_score(
        symbol="ETHUSDT",
        rvol=2.5,
        oi_change_pct=5.0,
        liquidation_signal="short",
        btc_direction="up",
        side="long",
        funding_rate=0.001,     # 극단값 양수 → long 과열
        sector_aligned=True,
        spread_pct=0.0003,
        tfi=0.6,
    )
    assert result.block_entry is True
    assert "funding_extreme_crowded" in result.block_reason


def test_funding_extreme_contrarian_not_blocked():
    """펀딩 극단값 + 반대방향(contrarian) → block 아님."""
    # funding_rate = +0.001 → long 과열 → short 진입은 contrarian (허용)
    result = compute_alt_score(
        symbol="ETHUSDT",
        rvol=2.0,
        oi_change_pct=-3.0,
        liquidation_signal="long",
        btc_direction="down",
        side="short",
        funding_rate=0.001,     # 극단값 양수 → short은 contrarian
        sector_aligned=False,
        spread_pct=0.0003,
        tfi=-0.5,
    )
    assert result.block_entry is False
    assert "funding_extreme_crowded" not in result.block_reason


def test_all_none_inputs():
    """전부 None → neutral, score 낮음, no crash."""
    result = compute_alt_score(
        symbol="UNKNOWNUSDT",
        rvol=None,
        oi_change_pct=None,
        liquidation_signal=None,
        btc_direction=None,
        side="long",
        funding_rate=None,
        sector_aligned=None,
        spread_pct=None,
        tfi=None,
    )
    assert isinstance(result, AltSignalResult)
    assert result.total_score >= 0.0
    assert result.block_entry is False  # None 입력은 블로킹 아님
    # 핵심: crash 없이 반환


def test_sector_map_lookup():
    """get_sector 반환값 검증."""
    assert get_sector("ETHUSDT") == "layer1"
    assert get_sector("ARBUSDT") == "layer2"
    assert get_sector("UNIUSDT") == "defi"
    assert get_sector("DOGEUSDT") == "meme"
    assert get_sector("BTCUSDT") == "btc_proxy"
    assert get_sector("XYZUSDT") is None
    # 대소문자 무관
    assert get_sector("ethusdt") == "layer1"


# ---------------------------------------------------------------------------
# btc_alignment 테스트
# ---------------------------------------------------------------------------


def test_btc_direction_up():
    result = get_btc_direction(
        btc_price_now=50300.0,
        btc_price_5m_ago=50000.0,
        btc_oi_change=2.0,
    )
    assert result == "up"  # 변화율 +0.6% > 0.15%


def test_btc_direction_down():
    result = get_btc_direction(
        btc_price_now=49900.0,
        btc_price_5m_ago=50000.0,
        btc_oi_change=None,
    )
    assert result == "down"  # 변화율 -0.2% < -0.15%


def test_btc_direction_neutral():
    result = get_btc_direction(
        btc_price_now=50010.0,
        btc_price_5m_ago=50000.0,
        btc_oi_change=None,
    )
    assert result == "neutral"  # 변화율 +0.02% < 0.15%


def test_btc_direction_none_inputs():
    result = get_btc_direction(None, None, None)
    assert result == "neutral"

    result = get_btc_direction(50000.0, None, None)
    assert result == "neutral"


def test_btc_direction_zero_price_ago():
    """5분 전 가격 0 → neutral (division by zero 방지)."""
    result = get_btc_direction(50000.0, 0.0, None)
    assert result == "neutral"


# ---------------------------------------------------------------------------
# axis_scores 구조 검증
# ---------------------------------------------------------------------------


def test_axis_scores_keys():
    """axis_scores 8개 키 모두 존재."""
    result = compute_alt_score(
        symbol="SOLUSDT",
        rvol=1.5,
        oi_change_pct=2.0,
        liquidation_signal="short",
        btc_direction="up",
        side="long",
        funding_rate=0.0001,
        sector_aligned=True,
        spread_pct=0.0003,
        tfi=0.3,
    )
    expected_keys = {"rvol", "oi_surge", "liquidation", "btc_alignment",
                     "funding", "sector", "spread", "tfi"}
    assert set(result.axis_scores.keys()) == expected_keys


def test_axis_scores_range():
    """각 축 점수는 0~12.5 범위."""
    result = compute_alt_score(
        symbol="SOLUSDT",
        rvol=3.0,
        oi_change_pct=10.0,
        liquidation_signal="short",
        btc_direction="up",
        side="long",
        funding_rate=-0.0002,
        sector_aligned=True,
        spread_pct=0.0001,
        tfi=1.0,
    )
    for axis, score in result.axis_scores.items():
        assert 0.0 <= score <= 12.5, f"Axis {axis} score {score} out of range"


def test_total_score_sum_of_axes():
    """total_score ≈ sum(axis_scores)."""
    result = compute_alt_score(
        symbol="BNBUSDT",
        rvol=1.8,
        oi_change_pct=3.0,
        liquidation_signal="short",
        btc_direction="up",
        side="long",
        funding_rate=0.0,
        sector_aligned=True,
        spread_pct=0.0004,
        tfi=0.4,
    )
    expected_total = sum(result.axis_scores.values())
    assert abs(result.total_score - expected_total) < 0.01


def test_grade_b_range():
    """score 50~70 → grade B."""
    result = compute_alt_score(
        symbol="LINKUSDT",
        rvol=1.2,
        oi_change_pct=1.0,
        liquidation_signal=None,
        btc_direction="neutral",
        side="long",
        funding_rate=0.0,
        sector_aligned=None,
        spread_pct=0.0005,
        tfi=0.3,
    )
    if 50.0 <= result.total_score < 70.0:
        assert result.grade == "B"


def test_grade_c_low_score():
    """grade C: score < 50."""
    result = compute_alt_score(
        symbol="PEPEUSDT",
        rvol=0.5,
        oi_change_pct=-1.0,
        liquidation_signal="long",
        btc_direction="down",
        side="long",
        funding_rate=0.0002,
        sector_aligned=False,
        spread_pct=0.0007,
        tfi=-0.3,
    )
    if result.total_score < 50.0:
        assert result.grade == "C"
