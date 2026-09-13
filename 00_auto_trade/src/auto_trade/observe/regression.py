"""빗각 재정의 — **실제 시각** 축 위의 log-가격 최소자승 + HAC t-stat (순수 함수).

구 빗각(:func:`observe.indicators.normalized_slope`)의 결함 두 가지를 여기서 없앤다.

1. **창이 봉 개수로 고정**(전 TF 14봉) → 1m 에서는 14분짜리 잡음이다. 여기서는 창을
   :mod:`observe.horizons` 의 **시간**(초)으로 받고 봉 수는 파생한다.
2. **x 축이 봉 인덱스** → 결측봉(거래소 공백·수집 gap)이 있으면 "봉 10개 = 10분"이라는 가정이
   깨져 기울기가 왜곡된다. 여기서는 x = **종결 시각(초)** 이라 gap 이 있어도 시간당 기울기가
   변하지 않는다(R3 §6 "bar count 와 실제 시간 혼동" 항).

값의 계급도 R3 §1 을 따른다 — 주력은 각도가 아니라 **log 기울기**(연속복리 수익률/시간)이고,
ATR 정규화 기울기는 가격 스케일을 지운 무차원 값이며, **각도(degree)는 UI 표현일 뿐**이다
(차트의 눈에 보이는 각도는 축 배율·화면 비율의 속성이지 데이터의 속성이 아니다).

:func:`observe.indicators.normalized_slope` 은 **그대로 둔다** — 기존 소비자
(`build_trend_facts` → `market_view` → 전략 organ)의 수치 parity 를 깨지 않기 위해서다.
그 소비자들을 이 모듈로 옮기는 것은 별 슬라이스(U9-b)다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import timedelta
from typing import Mapping, Optional, Sequence, Tuple

from .horizons import TREND_ANGLE, bars_in
from .models import CandleBar, Timeframe, timeframe_seconds

__all__ = [
    "K_UI",
    "MIN_REGRESSION_BARS",
    "TrendAngle",
    "hac_lag",
    "trend_angle",
    "trend_angles",
    "window_bars",
]

#: 각도 표시 계수 — ``degrees_ui = atan(K_UI × slope_atr_per_bar)``.
#: ``1.0`` = "봉당 1 ATR 이면 45°". 차트 픽셀 각도는 축 확대/축소로 변하므로 쓸 수 없고
#: (R3 §1 Gann 45° 규칙 항), 변동성 단위 위의 1×1 만이 스케일-불변 기준점이다.
#: **UI 전용**이다 — 판정·게이트가 이 값을 읽으면 그 순간 표시 계수가 전략 파라미터가 된다.
K_UI = 1.0

#: 표본 하한 — R3 §4: ``N < 30`` 이면 t-stat 금지(기술 통계로만). 그 아래는 아예 값을
#: 만들지 않는다(그려 놓고 "참고용"이라고 적는 것은 숨김이지 판정이 아니다).
MIN_REGRESSION_BARS = 30


@dataclass(frozen=True)
class TrendAngle:
    """한 지평의 빗각 판독 — 값·신뢰도·그 값이 선 창을 한 덩어리로 싣는다.

    ``anchor_seconds``/``anchor_price`` = 적합선의 무게중심(OLS 적합선은 항상 이 점을
    지난다). 소비자는 이 점 + 기울기로 선을 복원하므로 **표시층이 회귀를 다시 풀지 않는다**
    (다시 풀면 같은 화면에 두 자가 생긴다).
    """

    beta_log_per_second: float   #: 적합 원값 — log(가격) 기울기 / 초
    beta_log_per_bar: float      #: = per_second × TF 초 (봉당 연속복리 수익률)
    beta_log_per_hour: float     #: TF 간 비교용 시간 정규화 값(R3 §1 권고 1)
    beta_log_per_day: float
    slope_atr_per_bar: Optional[float]  #: 봉당 가격 기울기 ÷ ATR (무차원, ATR 없으면 None)
    t_stat: Optional[float]      #: Newey–West(HAC) 표준오차 기준 t — n<30 이거나 분산 0 이면 None
    r2: float
    n: int                       #: 적합에 실제 쓰인 종결봉 수(= ``bars_used``)
    window_seconds: int          #: 정책이 요구한 지평(초)
    span_seconds: float          #: 창이 **실제로** 덮은 시간(첫 종결 ~ 마지막 종결) — gap 진단용
    bars_required: int           #: 그 지평이 이 TF 에서 요구하는 봉 수
    bars_used: int
    hac_lag: int
    anchor_seconds: float        #: 적합선 무게중심의 epoch 초
    anchor_price: float          #: 그 시점의 적합 가격(= 창의 기하평균 가격)
    basis: str = "log_close"
    degrees_ui: Optional[float] = None

    def __post_init__(self) -> None:
        for name in ("beta_log_per_second", "beta_log_per_bar", "beta_log_per_hour",
                     "beta_log_per_day", "r2", "span_seconds", "anchor_seconds", "anchor_price"):
            value = getattr(self, name)
            if not math.isfinite(value):
                raise ValueError(f"trend angle {name} must be finite")
        if self.anchor_price <= 0.0:
            raise ValueError("trend angle anchor_price must be positive")
        if self.n < MIN_REGRESSION_BARS or self.bars_used != self.n:
            raise ValueError("trend angle n must equal bars_used and respect the sample floor")


def hac_lag(n: int) -> int:
    """Newey–West Bartlett 절단 lag = ``floor(4 × (n/100)^(2/9))`` (표준 rule of thumb).

    금융 시계열 잔차는 자기상관·이분산이 있어 일반 OLS 표준오차가 t 를 부풀린다(R3 §4).
    """
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise ValueError("HAC lag needs a positive sample size")
    return min(n - 1, int(math.floor(4.0 * (n / 100.0) ** (2.0 / 9.0))))


def window_bars(bars: Sequence[CandleBar], horizon_seconds: int) -> Tuple[CandleBar, ...]:
    """마지막 종결 시각 기준 ``horizon_seconds`` 안에 닫힌 종결봉들(시간순).

    창 선택의 SSOT — :func:`trend_angle` 이 쓰는 바로 그 선택이라, 소비자가 "몇 봉이 실제로
    있었나"를 물을 때 같은 답을 얻는다. 마지막 종결봉보다 나중에 닫히는 입력(진행봉이 섞여
    들어온 경우)은 **제외**된다: 미래 봉은 어떤 지평에도 들어가지 않는다(no-lookahead).
    """
    if isinstance(horizon_seconds, bool) or not isinstance(horizon_seconds, int) or horizon_seconds <= 0:
        raise ValueError("horizon_seconds must be a positive integer")
    if not bars:
        return ()
    end = max(bar.close_time for bar in bars)
    cutoff = end - timedelta(seconds=horizon_seconds)
    window = tuple(bar for bar in bars if cutoff < bar.close_time <= end)
    return tuple(sorted(window, key=lambda bar: bar.close_time))


def trend_angle(
    bars: Sequence[CandleBar],
    *,
    horizon_seconds: int,
    tf: Timeframe,
    atr: Optional[float],
) -> Optional[TrendAngle]:
    """한 시간 지평의 빗각 — ``x = 종결 시각(초)``, ``y = log(종가)`` 최소자승.

    ``None`` 을 돌려주는 경우(전부 fail-closed, 추정으로 메우지 않는다):
    표본이 :data:`MIN_REGRESSION_BARS` 미만 · 시각 분산 0(한 시점에 몰린 입력) · 적합이 비유한.
    종가의 유한·양수는 :class:`CandleBar` 가 이미 불변식으로 보장하므로(``models.py``
    ``"OHLC prices must be finite and positive"``) 여기서 다시 검사하지 않는다 — 같은 불변식을
    두 곳이 소유하면 그것이 이원화다.
    """
    tf_seconds = timeframe_seconds(tf)
    window = window_bars(bars, horizon_seconds)
    n = len(window)
    if n < MIN_REGRESSION_BARS:
        return None

    # epoch 초는 1.7e9 규모라 그대로 제곱하면 유효숫자를 잃는다 — 창 시작으로 평행이동한다.
    raw_x = tuple(bar.close_time.timestamp() for bar in window)
    shift = raw_x[0]
    xs = tuple(value - shift for value in raw_x)
    ys = tuple(math.log(bar.close) for bar in window)
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    dx = tuple(value - mean_x for value in xs)
    dy = tuple(value - mean_y for value in ys)
    s_xx = sum(value * value for value in dx)
    if not math.isfinite(s_xx) or s_xx <= 0.0:
        return None
    beta = sum(a * b for a, b in zip(dx, dy)) / s_xx
    if not math.isfinite(beta):
        return None

    residuals = tuple(b - beta * a for a, b in zip(dx, dy))
    ss_res = sum(value * value for value in residuals)
    ss_tot = sum(value * value for value in dy)
    # 변동이 0 인 창(전 종가 동일)은 "설명할 것이 없다" — 1.0 으로 올려 적합도를 위장하지 않는다.
    r2 = 0.0 if ss_tot <= 0.0 else max(0.0, min(1.0, 1.0 - ss_res / ss_tot))

    lag = hac_lag(n)
    scores = tuple(a * e for a, e in zip(dx, residuals))
    omega = sum(value * value for value in scores)
    for distance in range(1, lag + 1):
        weight = 1.0 - distance / (lag + 1.0)          # Bartlett kernel
        cross = sum(scores[i] * scores[i - distance] for i in range(distance, n))
        omega += 2.0 * weight * cross
    # 소표본 보정 n/(n-2) — 단순회귀의 자유도(기울기 + 절편 2개)를 반영한다.
    omega *= n / (n - 2.0)
    variance = omega / (s_xx * s_xx)
    t_stat: Optional[float] = None
    if math.isfinite(variance) and variance > 0.0:
        candidate = beta / math.sqrt(variance)
        t_stat = candidate if math.isfinite(candidate) else None

    anchor_price = math.exp(mean_y)                    # 적합선은 무게중심(mean_x, mean_y)을 지난다
    if not math.isfinite(anchor_price) or anchor_price <= 0.0:
        return None
    beta_log_per_bar = beta * tf_seconds
    # 가격축 기울기 = dP/dt = P × d(logP)/dt, 무게중심에서 평가(선형 표시 도면의 접선).
    price_slope_per_bar = anchor_price * beta_log_per_bar
    slope_atr_per_bar: Optional[float] = None
    if atr is not None and math.isfinite(atr) and atr > 0.0:
        candidate = price_slope_per_bar / atr
        slope_atr_per_bar = candidate if math.isfinite(candidate) else None

    return TrendAngle(
        beta_log_per_second=beta,
        beta_log_per_bar=beta_log_per_bar,
        beta_log_per_hour=beta * 3600.0,
        beta_log_per_day=beta * 86400.0,
        slope_atr_per_bar=slope_atr_per_bar,
        t_stat=t_stat,
        r2=r2,
        n=n,
        window_seconds=horizon_seconds,
        span_seconds=xs[-1] - xs[0],
        bars_required=bars_in(horizon_seconds, tf),   # 파생 산술은 정책이 소유한다
        bars_used=n,
        hac_lag=lag,
        anchor_seconds=shift + mean_x,
        anchor_price=anchor_price,
        degrees_ui=(None if slope_atr_per_bar is None
                    else math.degrees(math.atan(K_UI * slope_atr_per_bar))),
    )


def trend_angles(
    bars: Sequence[CandleBar], *, tf: Timeframe, atr: Optional[float]
) -> Mapping[str, Optional[TrendAngle]]:
    """정책의 S/M/L 3지평 빗각 — 키 = :data:`horizons.TREND_ANGLE` 의 역할 라벨.

    지평이 정책에 없는 TF 는 ``KeyError`` 로 닫힌다(R3 행이 없는 TF 에 값을 지어내지 않는다).
    """
    return {
        spec.role: trend_angle(bars, horizon_seconds=spec.seconds, tf=tf, atr=atr)
        for spec in TREND_ANGLE[tf]
    }
