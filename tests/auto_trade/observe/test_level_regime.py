"""인덱스 레벨 → 자기 이력 분위수 (대표님 2026-07-22 "레벨은 분위수로").

임계를 지어내지 않는 것이 이 모듈의 존재 이유다. "VIX 20 이상이면 위험" 같은 상수는
①대표님이 반복 지적한 임의 상수이고 ②레짐마다 틀리며 ③과거에 대시보드 15/20/28 vs 봇 20/30
불일치 사고를 낸 바로 그 형태다. 여기엔 cut-point 가 하나도 없고 분포가 판정한다.
"""

from __future__ import annotations

import pytest

from auto_trade.observe.level_regime import (
    DEFAULT_MIN_SAMPLES,
    classify_level_regime,
    level_percentile,
)

_HISTORY = [10.0 + i for i in range(40)]  # 10.0 … 49.0


def test_a_level_at_the_top_of_its_history_scores_high() -> None:
    regime = classify_level_regime("^VIX", 60.0, _HISTORY)
    assert regime is not None
    assert regime.percentile == pytest.approx(1.0)
    assert regime.score == pytest.approx(1.0)


def test_a_level_at_the_bottom_scores_low() -> None:
    regime = classify_level_regime("^VIX", 1.0, _HISTORY)
    assert regime is not None
    assert regime.percentile == pytest.approx(0.0)
    assert regime.score == pytest.approx(-1.0)


def test_the_median_is_the_neutral_point() -> None:
    regime = classify_level_regime("^VIX", 29.0, _HISTORY)  # 40개 중 20개가 이하
    assert regime is not None
    assert regime.percentile == pytest.approx(0.5)
    assert regime.score == pytest.approx(0.0)


def test_thin_history_yields_no_reading_rather_than_a_guess() -> None:
    """COLD-START LOCK: 표본 3개짜리 분위수는 통계가 아니라 노이즈다 → 침묵.

    이 기능이 수 주간 무동작인 것은 설계이지 결함이 아니다. 지어낸 초기 신호가 침묵보다 나쁘다.
    """
    assert classify_level_regime("^VIX", 30.0, [10.0, 20.0, 30.0]) is None
    assert level_percentile(30.0, [10.0, 20.0, 30.0]) is None

    # 경계: min_samples 를 정확히 채우면 그때부터 읽힌다.
    just_enough = [float(i) for i in range(DEFAULT_MIN_SAMPLES)]
    assert classify_level_regime("^VIX", 5.0, just_enough) is not None


def test_missing_samples_are_dropped_not_treated_as_zero() -> None:
    """결측을 0으로 세면 없는 관측이 '역대 최저'로 둔갑해 분위수를 끌어내린다."""
    dirty = _HISTORY + [None, float("nan"), "x"]
    clean = classify_level_regime("^VIX", 29.0, dirty)
    assert clean is not None
    assert clean.sample_count == len(_HISTORY)
    assert clean.percentile == pytest.approx(0.5)


def test_a_non_finite_level_yields_no_reading() -> None:
    assert classify_level_regime("^VIX", float("nan"), _HISTORY) is None
    assert classify_level_regime("^VIX", None, _HISTORY) is None


def test_the_score_carries_no_trading_direction_of_its_own() -> None:
    """레벨이 '높다'만 말한다 — 높은 게 좋은지 나쁜지는 시리즈를 아는 소비자의 몫이다.

    VIX 고점은 스트레스지만 10년물 고점의 방향성 의미는 논쟁적이라, 여기서 부호를 못 박으면
    한쪽은 반드시 틀린다.
    """
    vix = classify_level_regime("^VIX", 60.0, _HISTORY)
    tnx = classify_level_regime("^TNX", 60.0, _HISTORY)
    assert vix is not None and tnx is not None
    # 같은 분위수면 같은 점수 — 시리즈에 따라 부호를 바꾸지 않는다.
    assert vix.score == tnx.score


def test_the_window_tracks_the_prevailing_regime() -> None:
    """같은 절대 레벨도 이력이 바뀌면 판정이 바뀐다 — 고정 임계로는 불가능한 성질."""
    calm_era = [12.0 + (i % 5) * 0.5 for i in range(40)]   # 12~14 국면
    stressed_era = [35.0 + (i % 5) * 0.5 for i in range(40)]  # 35~37 국면

    assert classify_level_regime("^VIX", 20.0, calm_era).score == pytest.approx(1.0)
    assert classify_level_regime("^VIX", 20.0, stressed_era).score == pytest.approx(-1.0)


def test_min_samples_must_be_positive() -> None:
    with pytest.raises(ValueError):
        level_percentile(1.0, _HISTORY, min_samples=0)
