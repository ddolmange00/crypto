"""빗각 회귀 — 실제 시각 축 위의 log-가격 최소자승 + HAC t-stat.

잠그는 계약 넷: ①지수 추세를 **정확히** 복원한다 ②결측봉이 있어도 시간당 기울기가 흔들리지
않는다(봉 인덱스 축은 흔들린다 — 같은 데이터로 대조한다) ③표본 30 미만이면 값을 만들지
않는다 ④t 는 잡음을 반영한다(무잡음 ≫ 잡음). 그리고 대표님이 지적한 바로 그 대조 —
**1m 14봉 빗각은 잡음**이고 정책 지평(2시간)의 값과 자릿수가 다르다.
"""

from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data import horizons
from auto_trade.market_data.indicators import TREND_ATR_PERIOD, normalized_slope, warmed_wilder_atr
from auto_trade.market_data.models import CandleBar, Timeframe
from auto_trade.market_data.regression import (
    K_UI,
    MIN_REGRESSION_BARS,
    REGRESSION_VERSION,
    hac_lag,
    trend_angle,
    trend_angle_readings,
    trend_angles,
    window_bars,
)

T0 = datetime(2026, 9, 1, tzinfo=timezone.utc)
LOG_PER_SECOND = 5e-7          # 합성 추세: log(가격) 기울기 / 초


def _series(closes, tf_seconds: int, *, skip=()) -> tuple[CandleBar, ...]:
    """인덱스 = **원래 시각 슬롯**. ``skip`` 슬롯을 지우면 그 시각의 봉이 결측된다."""
    bars = []
    for index, close in enumerate(closes):
        if index in skip:
            continue
        open_time = T0 + timedelta(seconds=index * tf_seconds)
        bars.append(CandleBar(
            open_time=open_time, close_time=open_time + timedelta(seconds=tf_seconds),
            open=close, high=close * 1.002, low=close * 0.998, close=close, volume=1.0,
        ))
    return tuple(bars)


def _exponential(count: int, tf_seconds: int, rate: float = LOG_PER_SECOND) -> list[float]:
    return [100.0 * math.exp(rate * index * tf_seconds) for index in range(count)]


def test_trend_angle_recovers_an_exponential_trend_exactly():
    """log 축 적합이므로 지수 추세는 오차 없이 복원된다 — 그리고 시간 정규화가 맞물린다."""
    series = _series(_exponential(200, 60), 60)
    atr = warmed_wilder_atr(series, TREND_ATR_PERIOD)
    angle = trend_angle(series, horizon_seconds=7200, tf=Timeframe.M1, atr=atr)

    assert angle is not None
    assert angle.beta_log_per_second == pytest.approx(LOG_PER_SECOND, rel=1e-9)
    assert angle.beta_log_per_bar == pytest.approx(LOG_PER_SECOND * 60, rel=1e-9)
    assert angle.beta_log_per_hour == pytest.approx(LOG_PER_SECOND * 3600, rel=1e-9)
    assert angle.beta_log_per_day == pytest.approx(LOG_PER_SECOND * 86400, rel=1e-9)
    assert angle.r2 == pytest.approx(1.0)
    assert angle.basis == "log_close"
    # 창 = 2시간 = 120봉(선언은 시간, 봉 수는 파생).
    assert (angle.n, angle.bars_used, angle.bars_required) == (120, 120, 120)
    assert angle.window_seconds == 7200 and angle.span_seconds == pytest.approx(119 * 60)
    # 앵커 = 적합선 무게중심 = 창의 기하평균 가격(소비자가 회귀를 다시 풀지 않아도 되는 점).
    window = window_bars(series, 7200)
    expected_anchor = math.exp(sum(math.log(bar.close) for bar in window) / len(window))
    assert angle.anchor_price == pytest.approx(expected_anchor)
    assert angle.anchor_seconds == pytest.approx(
        sum(bar.close_time.timestamp() for bar in window) / len(window))
    # ATR 정규화 = 무게중심에서의 가격 기울기 ÷ ATR, 각도는 그 값의 atan(K_UI 고정).
    assert angle.slope_atr_per_bar == pytest.approx(
        angle.anchor_price * angle.beta_log_per_bar / atr)
    assert angle.degrees_ui == pytest.approx(
        math.degrees(math.atan(K_UI * angle.slope_atr_per_bar)))
    assert K_UI == 1.0                       # 봉당 1 ATR = 45°
    # ATR 이 없으면 무차원 값도 각도도 만들지 않는다(가격 스케일을 지울 자가 없다).
    without_atr = trend_angle(series, horizon_seconds=7200, tf=Timeframe.M1, atr=None)
    assert without_atr.slope_atr_per_bar is None and without_atr.degrees_ui is None
    assert without_atr.beta_log_per_bar == pytest.approx(angle.beta_log_per_bar)


def test_timestamp_axis_survives_missing_bars_where_the_index_axis_does_not():
    """결측 20봉이 창 **안쪽**에 있을 때: 시각 축은 정확, 봉 인덱스 축은 +28.8% 왜곡."""
    closes = _exponential(200, 60)
    gapped = _series(closes, 60, skip=set(range(140, 160)))
    angle = trend_angle(gapped, horizon_seconds=7200, tf=Timeframe.M1, atr=1.0)

    assert angle is not None
    truth = LOG_PER_SECOND * 60
    assert angle.beta_log_per_bar == pytest.approx(truth, rel=1e-9)
    # 창은 2시간을 덮지만 그 안의 봉은 100개뿐이다 — 그 사실을 숨기지 않고 싣는다.
    assert angle.bars_required == 120 and angle.bars_used == 100
    assert angle.span_seconds == pytest.approx(119 * 60)

    window = window_bars(gapped, 7200)
    ys = [math.log(bar.close) for bar in window]
    count = len(ys)
    mean_index = (count - 1) / 2.0
    mean_y = sum(ys) / count
    variance = sum((index - mean_index) ** 2 for index in range(count))
    index_beta = sum((index - mean_index) * (ys[index] - mean_y)
                     for index in range(count)) / variance
    assert index_beta == pytest.approx(truth * 1.28802880, rel=1e-6)   # 봉 인덱스 축의 왜곡
    assert abs(index_beta - truth) > 0.25 * truth

    # 연속 구간(결측 없음)에서는 두 축이 같은 답이다 — 차이는 gap 이 만든 것이다.
    intact = _series(closes, 60)
    assert trend_angle(intact, horizon_seconds=7200, tf=Timeframe.M1,
                       atr=1.0).beta_log_per_bar == pytest.approx(truth, rel=1e-9)


def test_no_angle_below_the_sample_floor_and_no_future_bars_in_the_window():
    """30 표본 미만 = 값 없음. 그리고 마지막 종결봉보다 나중 봉은 어떤 창에도 못 들어간다."""
    assert MIN_REGRESSION_BARS == 30
    series = _series(_exponential(200, 60), 60)
    assert trend_angle(series, horizon_seconds=29 * 60, tf=Timeframe.M1, atr=1.0) is None
    assert trend_angle(series, horizon_seconds=30 * 60, tf=Timeframe.M1, atr=1.0) is not None
    assert trend_angle((), horizon_seconds=7200, tf=Timeframe.M1, atr=1.0) is None
    assert window_bars((), 7200) == ()
    with pytest.raises(ValueError):
        window_bars(series, 0)
    # 비양수·비유한 종가는 log 축에 올릴 수 없는데, 그 불변식은 ``CandleBar`` 가 이미 소유한다
    # (여기서 다시 검사하면 같은 불변식을 두 곳이 갖는다 = 이원화).
    with pytest.raises(ValueError):
        CandleBar(open_time=T0, close_time=T0 + timedelta(seconds=60),
                  open=1.0, high=1.0, low=1.0, close=0.0, volume=1.0)
    # 창 선택은 마지막 종결 시각 기준이다(입력 순서가 뒤집혀도 같은 창).
    window = window_bars(series, 3600)
    assert len(window) == 60
    assert tuple(bar.close_time for bar in window_bars(tuple(reversed(series)), 3600)) == \
        tuple(bar.close_time for bar in window)


def test_hac_t_stat_reflects_residual_noise():
    """무잡음 창의 t 는 사실상 무한, 잡음 창은 유한하고 작다 — lag 은 표준 rule of thumb."""
    assert [hac_lag(n) for n in (30, 64, 100, 288, 1000)] == [3, 3, 4, 5, 6]
    with pytest.raises(ValueError):
        hac_lag(0)

    clean_closes = _exponential(200, 60)
    rng = random.Random(7)
    noisy_closes = [close * math.exp(rng.gauss(0.0, 0.004)) for close in clean_closes]
    clean = trend_angle(_series(clean_closes, 60), horizon_seconds=7200,
                        tf=Timeframe.M1, atr=1.0)
    noisy = trend_angle(_series(noisy_closes, 60), horizon_seconds=7200,
                        tf=Timeframe.M1, atr=1.0)

    assert clean.hac_lag == noisy.hac_lag == hac_lag(120)
    assert clean.r2 == pytest.approx(1.0) and noisy.r2 < 0.5
    assert clean.t_stat > 1e6 * abs(noisy.t_stat)
    # 잡음 창도 방향은 잃지 않되 크기는 과신하지 않는다.
    assert 0.0 < noisy.beta_log_per_bar < 3.0 * clean.beta_log_per_bar
    assert abs(noisy.t_stat) < 10.0


def test_one_minute_fourteen_bars_is_noise_next_to_the_policy_horizon():
    """대표님 지적의 실측 대조 — 60봉 주기 파동 위에서 14봉과 2시간 지평을 나란히 잰다.

    ①14봉(=14분) 지평은 표본 하한 미만이라 **값 자체가 없다**(t·R² 를 만들 수 없다).
    ②구 빗각(``normalized_slope`` lookback=14)은 그 창에서 +0.175 ATR/봉 을 내놓는다 —
    같은 순간 정책 S 지평(2시간·120봉)의 값은 -0.020 ATR/봉 으로 **부호까지 반대**다.
    즉 14봉 숫자는 추세가 아니라 파동의 국소 조각이다.
    """
    closes = [100.0 * math.exp(0.01 * math.sin(2 * math.pi * index / 60.0))
              for index in range(240)]
    series = _series(closes, 60)
    atr = warmed_wilder_atr(series, TREND_ATR_PERIOD)

    assert trend_angle(series, horizon_seconds=14 * 60, tf=Timeframe.M1, atr=atr) is None

    short = horizons.TREND_ANGLE[Timeframe.M1][0]
    assert horizons.bars_for(short, Timeframe.M1) == 120
    angle = trend_angle(series, horizon_seconds=short.seconds, tf=Timeframe.M1, atr=atr)
    assert angle is not None and angle.n == 120

    legacy = normalized_slope(tuple(bar.close for bar in series), atr, TREND_ATR_PERIOD)
    assert legacy == pytest.approx(0.17527968, rel=1e-6)
    assert angle.slope_atr_per_bar == pytest.approx(-0.01997474, rel=1e-6)
    assert legacy * angle.slope_atr_per_bar < 0                    # 부호가 반대
    assert abs(legacy) > 8.0 * abs(angle.slope_atr_per_bar)        # 자릿수도 다르다
    assert angle.r2 < 0.2                                          # 파동은 추세로 설명되지 않는다


def test_trend_angles_follows_the_policy_roles():
    """S/M/L 키는 정책 표에서 온다 — 정책에 없는 TF 는 조용히 폴백하지 않고 닫힌다."""
    series = _series(_exponential(400, 900), 900)
    angles = trend_angles(series, tf=Timeframe.M15, atr=1.0)
    assert list(angles) == ["S", "M", "L"]
    assert angles["S"].bars_required == 64 and angles["S"].n == 64
    assert angles["M"].bars_required == 288 and angles["M"].n == 288
    # L(3주=2016봉)은 보유 400봉을 넘는다 — 값은 보유분으로 나오되 required 가 부족을 말한다.
    assert angles["L"].bars_required == 2016 and angles["L"].n == 400
    assert horizons.resolve(horizons.TREND_ANGLE[Timeframe.M15][2], Timeframe.M15,
                            len(series)).status == "insufficient_history"
    for angle in angles.values():
        assert angle.beta_log_per_second == pytest.approx(LOG_PER_SECOND, rel=1e-9)
    with pytest.raises(KeyError):
        trend_angles(series, tf=Timeframe.M30, atr=1.0)


# ── 창 선택 규칙 · 자격 판정 (A4 검수 환류) ─────────────────────────────────────────


def test_window_bars_and_bars_in_agree_except_on_a_non_integer_horizon():
    """두 규칙의 차이를 **한 곳에 고정**한다 — 정책 표가 비정수 배로 가면 여기가 먼저 말한다.

    ``bars_in`` = ``seconds // tf_seconds``(정책 파생 산술), ``window_bars`` = 종결 시각 기준
    반개구간 ``(end - horizon, end]``. 지평이 TF 의 정수 배이면 둘은 같고, 아니면 종결 시각이
    구간 안이지만 봉 시작은 밖인 봉 하나만큼 ``window_bars`` 가 더 크다.
    """
    series = _series(_exponential(200, 60), 60)
    for horizon in (7_200, 3_600, 600):                       # 정수 배 — 같다
        assert len(window_bars(series, horizon)) == horizons.bars_in(horizon, Timeframe.M1)
    # 비정수 배 — 정확히 1 어긋난다(오늘 정책 표에는 이런 지평이 없다).
    assert horizons.bars_in(7_199, Timeframe.M1) == 119
    assert len(window_bars(series, 7_199)) == 120


def test_the_sample_floor_alone_would_have_let_a_thirty_bar_window_publish_every_horizon():
    """자격 판정은 ``resolve`` 가 한다 — 30봉 하한만으로는 세 지평이 전부 값을 낸다.

    A4 검수 실측: 1m 30봉 창에서 ``trend_angle`` 은 S(2h)·M(12h)·L(2d) 셋 다 값을 돌려준다
    (창이 짧으면 지평 안의 봉이 전부 = 30봉이므로 하한은 통과한다). 그것이 바로 "짧은 창을
    긴 지평이라 부르는" 결함이고, :func:`trend_angle_readings` 가 그 자리를 막는다.
    """
    series = _series(_exponential(30, 60), 60)
    raw = trend_angles(series, tf=Timeframe.M1, atr=1.0)
    assert all(angle is not None for angle in raw.values()), "순수 함수는 하한만 본다"

    readings = trend_angle_readings(series, tf=Timeframe.M1, atr=1.0)
    assert {reading.role: reading.status for reading in readings} == {
        "S": "insufficient_history",
        "M": "insufficient_history",
        "L": "insufficient_history",
    }
    assert all(reading.angle is None for reading in readings)


def test_the_regression_version_binds_the_implementation_constants():
    """정책 표 digest 는 표만 덮는다 — 수식이 바뀌면 이 값이 움직여야 한다(A4 지적 2)."""
    assert str(K_UI) in REGRESSION_VERSION
    assert str(MIN_REGRESSION_BARS) in REGRESSION_VERSION
    assert "hac" in REGRESSION_VERSION


def test_a_gappy_window_reports_its_span_so_the_equal_spacing_assumption_is_visible():
    """HAC lag 은 관측 순번 단위다 — gap 은 보정하지 않고 ``span_seconds`` 로 **드러낸다**."""
    dense = _series(_exponential(120, 60), 60)
    gappy = _series(_exponential(150, 60), 60, skip=tuple(range(60, 90)))
    angle_dense = trend_angle(dense, horizon_seconds=7_200, tf=Timeframe.M1, atr=1.0)
    angle_gappy = trend_angle(gappy, horizon_seconds=7_200, tf=Timeframe.M1, atr=1.0)
    assert angle_dense is not None and angle_gappy is not None
    # 등간격이면 span = (bars_used - 1) × TF초. gap 이 있으면 span 이 더 길다.
    assert angle_dense.span_seconds == pytest.approx((angle_dense.bars_used - 1) * 60)
    assert angle_gappy.span_seconds > (angle_gappy.bars_used - 1) * 60
