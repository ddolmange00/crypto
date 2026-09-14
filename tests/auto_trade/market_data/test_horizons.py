"""TF 시간지평 정책 SSOT — 봉 수는 **파생**이고 시간이 선언이다.

대표님 지시(2026-09-13)의 문제 클래스: "TF 와 무관하게 봉 개수로 고정된 시간지평". 여기서
잠그는 계약은 셋이다 — ①같은 시간 선언이 TF 마다 다른 봉 수로 파생된다 ②파생은 내림이라
선언한 시간을 절대 넘지 않는다 ③모자란 이력은 ``insufficient_history`` 로 **말한다**(짧은
창으로 몰래 대체하지 않는다).
"""

from __future__ import annotations

import pytest

from auto_trade.market_data import horizons
from auto_trade.market_data.horizons import (
    CANDLE_RETENTION,
    CVD_DIVERGENCE,
    HURST_RETURNS,
    PER_BAR_CONVENTIONS,
    PIVOT_K,
    POLICY_TIMEFRAMES,
    POLICY_VERSION,
    RV_BASELINE,
    STRUCTURE,
    TREND_ANGLE,
    Z_BASELINE_SAMPLES,
    HorizonSpec,
    bars_for,
    bars_in,
    policy_digest,
    resolve,
)
from auto_trade.market_data.indicators import (
    DEFAULT_EMA_STACK_PERIODS,
    EMA_WARMUP_FACTOR,
    TREND_ATR_PERIOD,
)
from auto_trade.market_data.models import Timeframe, timeframe_seconds


#: TF × (S, M, L) 빗각 지평이 파생하는 봉 수 — R3 표 범위 중앙값의 실제 결과.
#: 이 표가 이 슬라이스의 결론이다: 1m 의 빗각은 14봉(14분)이 아니라 120봉(2시간)부터 시작한다.
EXPECTED_TREND_BARS = {
    Timeframe.M1: (120, 720, 2880),
    Timeframe.M3: (80, 480, 2400),
    Timeframe.M5: (96, 576, 2016),
    Timeframe.M15: (64, 288, 2016),
    Timeframe.H1: (72, 240, 1440),
    Timeframe.H4: (36, 126, 360),
    Timeframe.D1: (45, 135, 540),
}


def test_trend_angle_bars_are_derived_per_timeframe_not_hardcoded():
    """같은 시간 선언 → TF 마다 다른 봉 수. 그리고 어떤 지평도 14봉이 아니다."""
    for tf, expected in EXPECTED_TREND_BARS.items():
        specs = TREND_ANGLE[tf]
        assert tuple(spec.role for spec in specs) == ("S", "M", "L")
        assert tuple(bars_for(spec, tf) for spec in specs) == expected
        for spec, bars in zip(specs, expected):
            # 선언한 시간을 실제로 덮는다(내림이므로 초과는 없고 부족은 TF 초 미만이다).
            assert bars * timeframe_seconds(tf) <= spec.seconds
            assert (bars + 1) * timeframe_seconds(tf) > spec.seconds
            # R3 §4 통계 하한 — 어떤 TF 의 어떤 지평도 30봉 아래로 내려가지 않는다.
            assert bars >= spec.min_bars == 30
        assert specs[0].preferred_bars == 50 and specs[1].preferred_bars == 100
        assert specs[2].preferred_bars == 100
        assert specs[0].seconds < specs[1].seconds < specs[2].seconds
    # 구 하드코딩(TREND_ATR_PERIOD=14)은 어느 TF 의 어느 지평에도 남아 있지 않다.
    assert all(14 not in bars for bars in EXPECTED_TREND_BARS.values())


def test_bars_for_floors_and_never_rounds_up():
    """정수 나눗셈 — 반올림하면 '선언한 시간보다 긴 창'이 되어 선언이 거짓이 된다."""
    spec = HorizonSpec("S", seconds=119, min_bars=2, preferred_bars=2)
    assert bars_for(spec, Timeframe.M1) == 1          # 119s / 60s = 1.98 → 1 (2 아님)
    assert bars_for(HorizonSpec("S", 120, 2, 2), Timeframe.M1) == 2
    assert bars_for(HorizonSpec("S", 59, 2, 2), Timeframe.M1) == 0
    # spec 판과 초 판은 **같은 나눗셈 하나**를 쓴다(회귀 등 spec 없는 소비자와 이원화 방지).
    assert bars_in(119, Timeframe.M1) == bars_for(spec, Timeframe.M1)
    assert bars_in(57_600, Timeframe.M15) == 64
    with pytest.raises(ValueError):
        bars_in(0, Timeframe.M1)
    # 달력 길이가 없는 TF 는 파생 자체가 닫힌다(fail-closed).
    with pytest.raises(ValueError):
        bars_for(TREND_ANGLE[Timeframe.M1][0], Timeframe.MO1)


def test_resolve_reports_shortfall_instead_of_silently_shortening():
    """이력이 모자라면 상태로 말한다 — 짧은 창으로 대체하지 않는다."""
    spec = TREND_ANGLE[Timeframe.M1][1]               # 1m M = 12h = 720봉
    short = resolve(spec, Timeframe.M1, bars_available=360)
    assert short.status == "insufficient_history"
    assert (short.bars, short.bars_available, short.seconds) == (720, 360, 43_200)
    assert short.tf is Timeframe.M1
    assert resolve(spec, Timeframe.M1, bars_available=720).status == "ok"
    assert resolve(spec, Timeframe.M1, bars_available=5_000).status == "ok"
    # 정책 자신이 표본 하한을 못 넘는 조합(1m 에서 14분 창)은 이력이 넘쳐도 ok 가 아니다.
    too_short = HorizonSpec("S", seconds=14 * 60, min_bars=30, preferred_bars=50)
    assert resolve(too_short, Timeframe.M1, bars_available=10_000).status == "insufficient_history"
    with pytest.raises(ValueError):
        resolve(spec, Timeframe.M1, bars_available=-1)


def test_every_policy_timeframe_carries_every_table_entry():
    """정책이 다루는 TF 는 표를 빠짐없이 갖는다 — 한 칸이 비면 소비자가 조용히 폴백한다."""
    assert set(POLICY_TIMEFRAMES) == set(TREND_ANGLE) == set(STRUCTURE)
    assert set(POLICY_TIMEFRAMES) == set(CVD_DIVERGENCE) == set(PIVOT_K) == set(CANDLE_RETENTION)
    for tf in POLICY_TIMEFRAMES:
        for table, counts in ((STRUCTURE, (50, 100, 200)), (CVD_DIVERGENCE, (20, 50, 100))):
            specs = table[tf]
            assert tuple(spec.role for spec in specs) == ("S", "M", "L")
            # 봉 수 관례를 그 TF 의 시간으로 선언한 것 — 되돌리면 원래 봉 수가 정확히 나온다.
            assert tuple(bars_for(spec, tf) for spec in specs) == counts
        assert 2 <= PIVOT_K[tf] <= 5
        assert CANDLE_RETENTION[tf] >= TREND_ANGLE[tf][2].seconds   # 보관이 L 창을 덮는다
    # 피벗 k 는 TF 가 길수록 커진다(단조 비감소) — R3 §3.
    ordered = [PIVOT_K[tf] for tf in POLICY_TIMEFRAMES]
    assert ordered == sorted(ordered)
    # R3 에 행이 없는 TF 는 비어 있다(보간해 지어내지 않는다).
    for missing in (Timeframe.M30, Timeframe.W1, Timeframe.MO1):
        assert missing not in TREND_ANGLE and missing not in PIVOT_K
        with pytest.raises(KeyError):
            TREND_ANGLE[missing]


def test_sample_class_stays_in_samples_and_time_class_in_seconds():
    """표본 수 계급(z·Hurst)은 초로 환산하지 않는다 — 환산하면 거짓말이 된다."""
    assert Z_BASELINE_SAMPLES == (100, 250) and HURST_RETURNS == (512, 1024)
    assert all(isinstance(value, int) for value in Z_BASELINE_SAMPLES + HURST_RETURNS)
    # RV 기준선은 TF 와 무관한 **시간**(1d/7d/30d)이다.
    assert tuple(spec.seconds for spec in RV_BASELINE) == (86_400, 604_800, 2_592_000)
    assert tuple(spec.min_bars for spec in RV_BASELINE) == (30, 100, 250)
    # 같은 시간 선언이 TF 마다 다른 표본 수로 파생된다(1d 창 = 1m 1440봉 · 1h 24봉).
    assert bars_for(RV_BASELINE[0], Timeframe.M1) == 1440
    assert bars_for(RV_BASELINE[0], Timeframe.H1) == 24


def test_per_bar_conventions_register_live_values_without_changing_them():
    """P 계급은 **등록만** 한다 — 값이 라이브 상수와 어긋나면 그것이 이원화다."""
    assert PER_BAR_CONVENTIONS["atr"].bar_periods == (TREND_ATR_PERIOD,)
    assert PER_BAR_CONVENTIONS["ema_stack"].bar_periods == tuple(DEFAULT_EMA_STACK_PERIODS)
    assert PER_BAR_CONVENTIONS["ema_stack"].warmup_multiple == EMA_WARMUP_FACTOR
    assert PER_BAR_CONVENTIONS["rsi"].bar_periods == (14,)
    assert PER_BAR_CONVENTIONS["adx"].bar_periods == (14,)
    assert PER_BAR_CONVENTIONS["bollinger"].bar_periods == (20,)
    assert PER_BAR_CONVENTIONS["bollinger"].scalars == (2.0,)
    assert PER_BAR_CONVENTIONS["supertrend"].bar_periods == (10,)
    assert PER_BAR_CONVENTIONS["supertrend"].scalars == (3.0,)
    # warm-up = 가장 긴 기간 × 배수(Wilder 10× / EMA 3×) — 계수(3.0·2.0)는 곱해지지 않는다.
    assert PER_BAR_CONVENTIONS["atr"].warmup_bars == 140
    assert PER_BAR_CONVENTIONS["ema_stack"].warmup_bars == 150
    assert PER_BAR_CONVENTIONS["supertrend"].warmup_bars == 100
    for convention in PER_BAR_CONVENTIONS.values():
        assert convention.source, "등록은 출처와 함께 — 출처 없는 숫자는 추정이다"


def test_policy_digest_is_stable_and_moves_only_with_the_table():
    """정책이 조용히 움직이면 해시가 바뀐다 — 바꾸려면 이 줄을 같이 고쳐야 한다."""
    assert POLICY_VERSION == "horizons.v1"
    assert policy_digest() == "03a55a349920181c86ddf3ad5563d42b77b5557c15c907fd372cb95372fabeee"
    assert policy_digest() == policy_digest()          # 순서 의존 없음(정렬 직렬화)


def test_horizon_spec_rejects_incoherent_declarations():
    """선언 자체의 모순은 부팅에서 죽는다(조용한 클램프 없음)."""
    with pytest.raises(ValueError):
        HorizonSpec("X", 3600, 30, 50)                 # 역할 라벨은 S/M/L 뿐
    with pytest.raises(ValueError):
        HorizonSpec("S", 0, 30, 50)
    with pytest.raises(ValueError):
        HorizonSpec("S", 3600, 1, 50)                  # 선 하나에 두 점은 있어야 한다
    with pytest.raises(ValueError):
        HorizonSpec("S", 3600, 50, 30)                 # preferred < min
    with pytest.raises(ValueError):
        horizons.PerBarConvention("x", (), 3, "src")
