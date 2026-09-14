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

from .horizons import TREND_ANGLE, HorizonResolution, bars_in, resolve
from .models import CandleBar, Timeframe, timeframe_seconds

__all__ = [
    "K_UI",
    "MIN_REGRESSION_BARS",
    "REGRESSION_VERSION",
    "TrendAngle",
    "TrendAngleReading",
    "hac_lag",
    "trend_angle",
    "trend_angle_readings",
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
#:
#: ⚠️ 이 하한은 **회귀가 성립하는가**만 본다. "정책 지평을 실제로 채웠는가"는 별개이고
#: :func:`trend_angle_readings` 가 :func:`horizons.resolve` 로 따로 판정한다 — 30봉만 보고
#: 값을 믿으면 1m 30봉짜리 창이 S·M·L 세 지평의 값을 전부 내놓는다(A4 검수 실측).
MIN_REGRESSION_BARS = 30

#: 이 모듈의 **구현 상수** 판(K_UI · HAC lag 규칙 · 표본 하한). 지평 정책 digest
#: (``horizons.policy_digest``)는 *표*만 덮으므로, 표가 그대로여도 여기 수식이 바뀌면 값이 바뀐다
#: — 그러면 정체성이 변하지 않은 채 숫자만 움직이는 구멍이 생긴다(A4 검수 지적 2). 그래서
#: 정책 버전을 정체성에 묶는 소비자는 이 값도 함께 묶는다(``TrendFacts.horizon_policy_version``).
REGRESSION_VERSION = "regression.v1(k_ui=1.0,hac=bartlett_4n2_9,min_bars=30,axis=close_time)"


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

    **lag 은 관측 순번 단위다(등간격 가정).** 회귀의 x 축은 실제 종결 시각이라 gap 이 있어도
    기울기는 왜곡되지 않지만, HAC 의 "lag 1 = 한 봉 전"은 그 봉이 1분 전인지 10분 전인지
    구분하지 않는다. 이것을 보정하지 않고 **사실에 적어 둔다**: :class:`TrendAngle` 의
    ``span_seconds`` 와 ``bars_used`` 를 비교하면 창이 실제로 등간격이었는지 드러난다
    (``span ≈ (bars_used - 1) × tf_seconds`` 이면 gap 없음). 시간-커널 HAC 로 바꾸는 것은
    수식 변경이라 근거와 :data:`REGRESSION_VERSION` bump 가 함께 와야 한다.
    """
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise ValueError("HAC lag needs a positive sample size")
    return min(n - 1, int(math.floor(4.0 * (n / 100.0) ** (2.0 / 9.0))))


def window_bars(bars: Sequence[CandleBar], horizon_seconds: int) -> Tuple[CandleBar, ...]:
    """마지막 종결 시각 기준 ``horizon_seconds`` 안에 닫힌 종결봉들(시간순).

    창 선택의 SSOT — :func:`trend_angle` 이 쓰는 바로 그 선택이라, 소비자가 "몇 봉이 실제로
    있었나"를 물을 때 같은 답을 얻는다. 마지막 종결봉보다 나중에 닫히는 입력(진행봉이 섞여
    들어온 경우)은 **제외**된다: 미래 봉은 어떤 지평에도 들어가지 않는다(no-lookahead).

    **선택 규칙 = 종결 시각 기준 반개구간** ``(end - horizon, end]``. :func:`horizons.bars_in` 의
    ``seconds // tf_seconds`` 와 두 규칙이 갈리는 유일한 자리는 지평이 TF 의 정수 배가 **아닐**
    때다(1m 에서 7,199초 → ``bars_in`` 119 vs 여기 120: 120번째 봉의 종결이 구간 안이지만 그
    봉의 시작은 구간 밖이다). 정책 표는 전부 정수 배라 오늘 라이브 차이는 0 이고, 이 규칙이
    맞는 쪽이다 — 회귀의 관측 단위는 **종결 시각 한 점**이지 봉의 구간 전체가 아니기 때문이다.
    비정수 배 지평을 도입하려면 ``bars_required``(정책 파생)와 ``bars_used``(여기)가 1 어긋나
    ``resolve`` 가 ok 를 내주므로, 그 자리에서 규칙을 다시 정한다(테스트가 차이를 고정한다:
    ``test_regression.py::test_window_bars_and_bars_in_agree_except_on_a_non_integer_horizon``).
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


@dataclass(frozen=True)
class TrendAngleReading:
    """한 역할(S/M/L)의 빗각 **판독** — 값과 "그 값을 낼 자격이 있었나"를 한 덩어리로.

    :class:`TrendAngle` 만으로는 부족하다: 적합은 :data:`MIN_REGRESSION_BARS` 만 넘으면 성공하지만
    정책 지평이 요구한 봉 수는 그보다 훨씬 클 수 있고, 그 차이를 소비자가 따로 비교하게 두면
    "3일 창"이라 이름 붙은 146봉 적합이 조용히 통과한다 — 대표님이 지적한 14봉 결함과 **같은
    형태**다. 그래서 자격 판정(:class:`~auto_trade.market_data.horizons.HorizonResolution`)을 값
    옆에 붙이고, 자격이 없으면 :attr:`angle` 을 아예 싣지 않는다(짧은 창으로 대체하지 않는다).
    """

    role: str
    window: HorizonResolution
    angle: Optional[TrendAngle]

    def __post_init__(self) -> None:
        if self.role not in ("S", "M", "L"):
            raise ValueError(f"trend angle reading role must be S/M/L: {self.role!r}")
        if self.window.seconds <= 0 or self.window.bars < 0:
            raise ValueError("trend angle reading carries a malformed horizon resolution")
        if self.angle is not None and self.window.status != "ok":
            raise ValueError("an insufficient horizon must not carry an angle")
        if self.angle is not None and self.angle.window_seconds != self.window.seconds:
            raise ValueError("trend angle reading window must match the angle it carries")

    @property
    def status(self) -> str:
        """``"ok"`` | ``"insufficient_history"`` — 판정의 단일 출처는 정책의 resolve 다."""
        return self.window.status


def trend_angle_readings(
    bars: Sequence[CandleBar], *, tf: Timeframe, atr: Optional[float]
) -> Tuple[TrendAngleReading, ...]:
    """정책 S/M/L 3지평의 판독 — 자격 미달 지평은 **값 없이 사유만** 싣는다.

    자격 = 그 지평이 이 TF 에서 요구하는 봉 수(:func:`horizons.bars_for`)를 창이 실제로 채웠고,
    그 요구량 자체가 통계 하한을 넘을 것(:func:`horizons.resolve` 의 두 조건). 채우지 못한
    지평은 ``status="insufficient_history"`` 로 남는다 — 짧은 창에서 억지로 적합한 숫자를
    "그 지평의 빗각"이라 부르지 않는다.

    지평이 정책에 없는 TF 는 ``KeyError`` 로 닫힌다(:func:`trend_angles` 와 같은 규율).
    """
    readings = []
    for spec in TREND_ANGLE[tf]:
        window = window_bars(bars, spec.seconds)
        resolution = resolve(spec, tf, len(window))
        angle = (
            trend_angle(bars, horizon_seconds=spec.seconds, tf=tf, atr=atr)
            if resolution.status == "ok"
            else None
        )
        readings.append(TrendAngleReading(spec.role, resolution, angle))
    return tuple(readings)
