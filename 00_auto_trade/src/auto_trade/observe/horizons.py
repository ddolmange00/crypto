"""TF 시간지평 정책 SSOT — 봉 개수가 아니라 **시간**으로 선언하는 단일 표.

대표님 지시(2026-09-13): *"빗각이 TF 별로 14봉 하드코딩 = 최종 아님. 1분봉 14개로 빗각을
그릴 수 없다."* 문제 클래스 = **TF 와 무관하게 봉 개수로 고정된 시간지평 파라미터**.
1m 의 14봉은 14분이고 4h 의 14봉은 2.3일이다 — 같은 숫자가 TF 마다 다른 시간을 뜻하는데
같은 뜻인 척했다. 그래서 이 모듈은 지평을 **초**로 선언하고, 봉 수는 TF 로 나눠 **파생**한다
(`bars = seconds // tf_seconds`, 반올림 없음).

세 계급을 구분한다 — 섞으면 다시 이원화된다.

* **H(시간) 계급** — 시간으로 선언해야 하는 창: 빗각/회귀, 구조(HH/HL), CVD 다이버전스,
  실현변동성 기준선, 캔들 보관. 본 모듈이 초로 소유한다.
* **S(표본) 계급** — *시간*이 아니라 *표본 수*가 근거인 값: z/percentile 기준선, Hurst
  returns. 초로 환산하면 거짓말이 되므로 표본 수 그대로 둔다
  (:data:`Z_BASELINE_SAMPLES`, :data:`HURST_RETURNS`).
* **P(봉단위 관례) 계급** — RSI/ATR/ADX/EMA/볼린저/슈퍼트렌드처럼 **봉 수 자체가 관례**인
  기간. 값은 바꾸지 않고(전략 결정은 별건) :data:`PER_BAR_CONVENTIONS` 에 warm-up 배수와
  함께 **등록만** 한다 — "이 14 는 ATR 관례이지 추세 지평이 아니다"를 코드가 말하게 하는 것이
  본 등록의 목적이다.

근거 = R3 리서치(`pipeline/results/session_20260913_upgrade_bundle/research/R3_horizons_gpt_luna.md`,
GPT luna + 웹, 2026-09-13). **표의 모든 숫자는 `# unverified initial`** 이다 — R3 가 제시한
crypto-perp 설계 휴리스틱 범위의 중앙값이며, 특정 전략에서 최적이라는 실증은 아직 없다.
값을 움직이려면 백테/실측 근거와 함께 :data:`POLICY_VERSION` 을 올린다.

정책이 다루지 않는 TF(`M30`/`W1`/`MO1`)는 R3 에 행이 없다 — 조회는 ``KeyError`` 로 **닫힌다**
(보간해 지어내지 않는다, 0-A).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Iterable, Mapping, Tuple

from .models import Timeframe, timeframe_seconds

__all__ = [
    "POLICY_VERSION",
    "POLICY_TIMEFRAMES",
    "HorizonSpec",
    "HorizonResolution",
    "bars_in",
    "bars_for",
    "resolve",
    "policy_digest",
    "TREND_ANGLE",
    "STRUCTURE",
    "CVD_DIVERGENCE",
    "RV_BASELINE",
    "PIVOT_K",
    "Z_BASELINE_SAMPLES",
    "HURST_RETURNS",
    "CANDLE_RETENTION",
    "PER_BAR_CONVENTIONS",
    "PerBarConvention",
    "ROLE_SHORT",
    "ROLE_MEDIUM",
    "ROLE_LONG",
    "policy_window_bars",
    "sample_window_bars",
    "required_window_bars",
]

#: 정책 버전 — 표의 숫자가 바뀌면 올린다(파생 산출물·replay 요구 세트가 이 값에 결합한다).
POLICY_VERSION = "horizons.v1"

_MINUTE = 60
_HOUR = 3600
_DAY = 86_400
_WEEK = 7 * _DAY
#: 달력 달이 아니라 **30일 고정**(정책 산술은 고정 길이여야 봉 수 파생이 결정론적이다).
_MONTH = 30 * _DAY
_YEAR = 365 * _DAY

#: 이 정책이 값을 갖는 TF. 나머지 :class:`Timeframe` 멤버는 R3 행이 없어 **의도적으로 비어 있다**.
POLICY_TIMEFRAMES: Tuple[Timeframe, ...] = (
    Timeframe.M1, Timeframe.M3, Timeframe.M5, Timeframe.M15,
    Timeframe.H1, Timeframe.H4, Timeframe.D1,
)

#: S/M/L 역할 라벨 — 어느 표든 3지평은 이 순서/이름이다.
ROLE_SHORT, ROLE_MEDIUM, ROLE_LONG = "S", "M", "L"
_ROLES: Tuple[str, str, str] = (ROLE_SHORT, ROLE_MEDIUM, ROLE_LONG)


@dataclass(frozen=True)
class HorizonSpec:
    """한 지평의 정책 선언 — **시간**(초)과 그 시간이 요구하는 표본 하한.

    ``seconds`` 만이 SSOT 다. 봉 수는 :func:`bars_for` 가 TF 로 나눠 파생하므로 TF 가 달라도
    "같은 시간"을 본다. ``min_bars`` 는 통계적 하한(그 아래는 값을 만들지 않는다),
    ``preferred_bars`` 는 신뢰 구간이 쓸만해지는 권고선이다(둘 다 강제는 :func:`resolve`).
    """

    role: str
    seconds: int
    min_bars: int
    preferred_bars: int

    def __post_init__(self) -> None:
        if self.role not in _ROLES:
            raise ValueError(f"horizon role must be one of {_ROLES}: {self.role!r}")
        for name in ("seconds", "min_bars", "preferred_bars"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"horizon {name} must be a positive integer")
        if self.min_bars < 2:
            raise ValueError("horizon min_bars must be at least two (a line needs two points)")
        if self.preferred_bars < self.min_bars:
            raise ValueError("horizon preferred_bars must be at least min_bars")


@dataclass(frozen=True)
class HorizonResolution:
    """정책 지평 × 실제 보유량 판정 — 그릴 수 있나, 없으면 얼마가 모자라나."""

    bars: int              #: 이 TF 에서 그 시간이 요구하는 봉 수(= 필요량)
    seconds: int           #: 정책이 선언한 시간(초)
    tf: Timeframe
    status: str            #: ``"ok"`` | ``"insufficient_history"``
    bars_available: int    #: 실제 보유 종결봉 수


def bars_in(seconds: int, tf: Timeframe) -> int:
    """시간(초) → 그 TF 의 봉 수. **정수 나눗셈**(반올림 없음) — 파생 산술의 유일한 소유자.

    반올림하면 "요구한 시간보다 더 긴 창"이 되어 지평 선언이 거짓이 된다. 내림은 항상
    선언한 시간 **이내**를 본다. spec 없이 초만 가진 소비자(회귀 등)도 같은 규칙을 쓰라고
    spec 판(:func:`bars_for`)과 분리해 둔다 — 같은 나눗셈을 두 곳이 적으면 그것이 이원화다.
    """
    if isinstance(seconds, bool) or not isinstance(seconds, int) or seconds <= 0:
        raise ValueError("horizon seconds must be a positive integer")
    return seconds // timeframe_seconds(tf)


def bars_for(spec: HorizonSpec, tf: Timeframe) -> int:
    """그 TF 에서 ``spec.seconds`` 를 덮는 봉 수(= :func:`bars_in` 의 spec 판)."""
    return bars_in(spec.seconds, tf)


def resolve(spec: HorizonSpec, tf: Timeframe, bars_available: int) -> HorizonResolution:
    """보유 봉 수로 그 지평을 실제로 산출할 수 있는지 판정한다.

    ``ok`` 조건 두 개 — ①보유량이 필요량 이상이고 ②그 필요량 자체가 통계 하한
    (``spec.min_bars``) 이상일 것. ②가 없으면 "1m 에서 14분 창"처럼 **정책 자신이 하한을 못
    넘는 조합**이 조용히 통과한다(그게 이 슬라이스가 없애려는 바로 그 결함이다).
    """
    if isinstance(bars_available, bool) or not isinstance(bars_available, int) or bars_available < 0:
        raise ValueError("bars_available must be a non-negative integer")
    required = bars_for(spec, tf)
    ok = bars_available >= required and required >= spec.min_bars
    return HorizonResolution(
        bars=required, seconds=spec.seconds, tf=tf,
        status="ok" if ok else "insufficient_history",
        bars_available=bars_available,
    )


def _trend_angle_specs(short_s: int, medium_s: int, long_s: int) -> Tuple[HorizonSpec, HorizonSpec, HorizonSpec]:
    """빗각 3지평 — 하한은 R3 §4(N<30 이면 t-stat 금지), 권고는 50(운영)/100(견고)."""
    return (
        HorizonSpec(ROLE_SHORT, short_s, min_bars=30, preferred_bars=50),
        HorizonSpec(ROLE_MEDIUM, medium_s, min_bars=30, preferred_bars=100),
        HorizonSpec(ROLE_LONG, long_s, min_bars=30, preferred_bars=100),
    )


#: **빗각/회귀 지평** — "이 TF 에서 추세를 몇 **시간** 볼 것인가". R3 §2 범위의 중앙값.
#: (구 구현은 전 TF 가 14봉 = 1m 14분 · 4h 2.3일이었다 — 같은 숫자, 다른 시간.)
TREND_ANGLE: Mapping[Timeframe, Tuple[HorizonSpec, HorizonSpec, HorizonSpec]] = {
    Timeframe.M1: _trend_angle_specs(2 * _HOUR, 12 * _HOUR, 2 * _DAY),        # unverified initial
    Timeframe.M3: _trend_angle_specs(4 * _HOUR, 24 * _HOUR, 5 * _DAY),        # unverified initial
    Timeframe.M5: _trend_angle_specs(8 * _HOUR, 2 * _DAY, 7 * _DAY),          # unverified initial
    Timeframe.M15: _trend_angle_specs(16 * _HOUR, 3 * _DAY, 3 * _WEEK),       # unverified initial
    Timeframe.H1: _trend_angle_specs(3 * _DAY, 10 * _DAY, 2 * _MONTH),        # unverified initial
    Timeframe.H4: _trend_angle_specs(6 * _DAY, 3 * _WEEK, 60 * _DAY),         # unverified initial
    Timeframe.D1: _trend_angle_specs(45 * _DAY, 135 * _DAY, 540 * _DAY),      # unverified initial
}


def _bar_count_specs(counts: Tuple[int, int, int], tf: Timeframe) -> Tuple[HorizonSpec, HorizonSpec, HorizonSpec]:
    """봉 수 관례를 **그 TF 의 시간**으로 선언한다 — 관례는 유지하되 시간 뜻을 잃지 않는다.

    ``min_bars = preferred_bars = 그 봉 수`` — 창 전체가 있어야 그 관례이고, R3 는 이 계열에
    별도 권고선을 주지 않았다(없는 권고를 지어내지 않는다).
    """
    seconds = timeframe_seconds(tf)
    return tuple(  # type: ignore[return-value]
        HorizonSpec(role, count * seconds, min_bars=count, preferred_bars=count)
        for role, count in zip(_ROLES, counts)
    )


#: **구조(HH/HL·스윙 다리) 창** — R3 최종표 "HH/HL structure" 행 = 50/100/200 봉.
STRUCTURE: Mapping[Timeframe, Tuple[HorizonSpec, HorizonSpec, HorizonSpec]] = {
    tf: _bar_count_specs((50, 100, 200), tf) for tf in POLICY_TIMEFRAMES   # unverified initial
}

#: **CVD/플로우 다이버전스 창** — R3 §3 "고정 14 금지, 20/50/100 봉 또는 빗각 S/M/L".
CVD_DIVERGENCE: Mapping[Timeframe, Tuple[HorizonSpec, HorizonSpec, HorizonSpec]] = {
    tf: _bar_count_specs((20, 50, 100), tf) for tf in POLICY_TIMEFRAMES     # unverified initial
}

#: **실현변동성 기준선** — TF 와 무관한 **시간**(1d/7d/30d). 표본 하한은 R3 의 바닥
#: (≥30/100/250 returns)이고 R3 는 별도 권고선을 주지 않아 ``preferred = min`` 으로 둔다.
RV_BASELINE: Tuple[HorizonSpec, HorizonSpec, HorizonSpec] = (
    HorizonSpec(ROLE_SHORT, 1 * _DAY, min_bars=30, preferred_bars=30),       # unverified initial
    HorizonSpec(ROLE_MEDIUM, 7 * _DAY, min_bars=100, preferred_bars=100),    # unverified initial
    HorizonSpec(ROLE_LONG, 30 * _DAY, min_bars=250, preferred_bars=250),     # unverified initial
)

#: **스윙 피벗 k** — 좌우 k 봉 확인(오른쪽 k 봉이 닫혀야 확정 = 지연 k 봉). R3 §3.
#: TF 가 길수록 한 피벗이 대표하는 구조가 커서 k 가 커진다.
PIVOT_K: Mapping[Timeframe, int] = {
    Timeframe.M1: 2, Timeframe.M3: 2, Timeframe.M5: 3, Timeframe.M15: 3,     # unverified initial
    Timeframe.H1: 4, Timeframe.H4: 4, Timeframe.D1: 5,                       # unverified initial
}

#: **z/percentile 기준선 = 표본 수**(최소, 권고). 시간이 아니다 — 초로 환산하지 않는다. R3 §4.
Z_BASELINE_SAMPLES: Tuple[int, int] = (100, 250)                             # unverified initial

#: **Hurst returns = 표본 수**(바닥, 권고). R3 §3/§4 — 512 하한, 1024 권고.
HURST_RETURNS: Tuple[int, int] = (512, 1024)                                 # unverified initial

#: **캔들 보관 목표(초)** — R3 §5 표. 회귀 L 창 + warm-up + Hurst 1024 를 동시에 수용하는 길이.
CANDLE_RETENTION: Mapping[Timeframe, int] = {
    Timeframe.M1: 2 * _DAY,                                                  # unverified initial
    Timeframe.M3: 5 * _DAY,                                                  # unverified initial
    Timeframe.M5: 10 * _DAY,                                                 # unverified initial
    Timeframe.M15: 30 * _DAY,                                                # unverified initial
    Timeframe.H1: 90 * _DAY,                                                 # unverified initial
    Timeframe.H4: 365 * _DAY,                                                # unverified initial
    Timeframe.D1: 3 * _YEAR,                                                 # unverified initial
}


@dataclass(frozen=True)
class PerBarConvention:
    """P 계급 등록 — **봉 수 자체가 관례**인 지표 기간(값은 정책이 바꾸지 않는다).

    ``bar_periods`` 만 warm-up 이 곱해지는 봉 단위이고, ``scalars`` 는 봉이 아닌 계수
    (예: 슈퍼트렌드 ATR 배수 3.0)다 — 한 튜플에 섞으면 warm-up 계산이 계수까지 곱한다.
    """

    name: str
    bar_periods: Tuple[int, ...]
    warmup_multiple: int
    source: str
    scalars: Tuple[float, ...] = ()

    def __post_init__(self) -> None:
        if not self.bar_periods:
            raise ValueError("per-bar convention must declare at least one bar period")
        for period in self.bar_periods:
            if isinstance(period, bool) or not isinstance(period, int) or period < 2:
                raise ValueError("per-bar period must be an integer of at least two")
        if isinstance(self.warmup_multiple, bool) or not isinstance(self.warmup_multiple, int) \
                or self.warmup_multiple < 1:
            raise ValueError("warm-up multiple must be a positive integer")

    @property
    def warmup_bars(self) -> int:
        """수렴까지 필요한 종결봉 수 = 가장 긴 기간 × warm-up 배수."""
        return max(self.bar_periods) * self.warmup_multiple


#: P 계급 등록부. **값은 현행 라이브 상수 그대로**(전략 결정은 별건 — 본 등록은 "이 숫자는
#: 시간 지평이 아니라 봉단위 관례"라는 분류와 warm-up 배수를 남기는 것이 전부다).
#: warm-up 배수 = R3 §4(Wilder 10×, EMA 3–5×). EMA 는 저장소가 이미 고정한 3 을 쓴다
#: (``observe/indicators.py::EMA_WARMUP_FACTOR`` — 없는 값을 올려 쓰지 않는다).
PER_BAR_CONVENTIONS: Mapping[str, PerBarConvention] = {
    "rsi": PerBarConvention(
        "rsi", (14,), 10, "weapons/A6_breakdown_short_swing/detectors.py:127 (a6_rsi_period)"),
    "atr": PerBarConvention(
        "atr", (14,), 10, "observe/indicators.py TREND_ATR_PERIOD"),
    "adx": PerBarConvention(
        "adx", (14,), 10, "observe/conditions.py _ADX_PERIOD"),
    "ema_stack": PerBarConvention(
        "ema_stack", (9, 20, 21, 50), 3, "observe/indicators.py DEFAULT_EMA_STACK_PERIODS"),
    "bollinger": PerBarConvention(
        "bollinger", (20,), 3, "weapons/BM2_vol_contraction_scalp/manifest.py:88 (bm2_bb_period)",
        scalars=(2.0,)),
    "supertrend": PerBarConvention(
        "supertrend", (10,), 10, "weapons/BM3_day5m_transition_day/detectors.py:126 (bm3_st_period)",
        scalars=(3.0,)),
}


def policy_digest() -> str:
    """표 전체의 안정 해시 — 정책이 조용히 움직이면 이 값이 바뀐다(테스트가 고정한다)."""
    payload = {
        "version": POLICY_VERSION,
        "timeframes": [tf.value for tf in POLICY_TIMEFRAMES],
        "trend_angle": {
            tf.value: [[s.role, s.seconds, s.min_bars, s.preferred_bars] for s in specs]
            for tf, specs in TREND_ANGLE.items()
        },
        "structure": {
            tf.value: [[s.role, s.seconds, s.min_bars, s.preferred_bars] for s in specs]
            for tf, specs in STRUCTURE.items()
        },
        "cvd_divergence": {
            tf.value: [[s.role, s.seconds, s.min_bars, s.preferred_bars] for s in specs]
            for tf, specs in CVD_DIVERGENCE.items()
        },
        "rv_baseline": [[s.role, s.seconds, s.min_bars, s.preferred_bars] for s in RV_BASELINE],
        "pivot_k": {tf.value: k for tf, k in PIVOT_K.items()},
        "z_baseline_samples": list(Z_BASELINE_SAMPLES),
        "hurst_returns": list(HURST_RETURNS),
        "candle_retention": {tf.value: seconds for tf, seconds in CANDLE_RETENTION.items()},
        "per_bar": {
            name: [convention.bar_periods, convention.warmup_multiple, convention.scalars]
            for name, convention in PER_BAR_CONVENTIONS.items()
        },
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# ── 창 크기 파생 — 봉 수를 요구하는 **모든** 소비자가 통과하는 단 하나의 접점 ────────────────
#
# 이 블록이 "창 산술은 한 곳에서" 다. 같은 max 를 두 곳이 계산하면(수집이 fetch 창을, 저장소가
# 보유 판정을 각자 계산하면) 그것이 이원화이고, 둘이 어긋나는 날 "받아온 창"과 "요구한 창"이
# 조용히 갈라진다. 그래서 정책이 계산하고 소비자는 **자기 floor 만 넘긴다**.


def _long_horizon_bars(
    table: Mapping[Timeframe, Tuple[HorizonSpec, HorizonSpec, HorizonSpec]], tf: Timeframe
) -> int:
    """표의 L(가장 긴) 지평이 이 TF 에서 요구하는 봉 수. 정책 행이 없는 TF 는 0(요구 없음)."""
    specs = table.get(tf)
    return 0 if specs is None else bars_for(specs[2], tf)


def policy_window_bars(tf: Timeframe) -> int:
    """이 TF 에서 **시간 지평(H 계급)** 이 요구하는 가장 긴 창(봉 수).

    빗각 L · 구조 L · CVD 다이버전스 L 의 최댓값이다. L 만 보는 이유는 S/M 이 L 의 접미사라
    가장 긴 하나가 셋을 전부 덮기 때문이다. 정책 행이 없는 TF 는 ``0`` — "이 TF 에 시간 지평
    요구가 없다"이지 "창이 필요 없다"가 아니다(표본 요구는 :func:`sample_window_bars` 소관).
    """
    return max(
        _long_horizon_bars(TREND_ANGLE, tf),
        _long_horizon_bars(STRUCTURE, tf),
        _long_horizon_bars(CVD_DIVERGENCE, tf),
    )


def sample_window_bars() -> int:
    """**표본(S 계급)** 기준선이 요구하는 봉 수 — TF 와 무관하다(그것이 S 계급의 뜻이다).

    가장 긴 표본 소비자는 백분위/z 기준선(:data:`Z_BASELINE_SAMPLES` 의 하한)이고, 그 표본
    하나하나가 봉단위 관례 창(:data:`PER_BAR_CONVENTIONS` ``"atr"``)을 평활한 값이라 창은
    ``기준선 표본 + 관례 기간`` 이다. ``+1`` 은 "현재 값은 자기 기준선에 들어가지 않는다"는
    규칙(``indicators.build_range_vol_facts`` 의 prior 배제)이 요구하는 한 봉이다.
    """
    return Z_BASELINE_SAMPLES[0] + max(PER_BAR_CONVENTIONS["atr"].bar_periods) + 1


def required_window_bars(tf: Timeframe, *, floor_bars: Iterable[int] = ()) -> int:
    """이 TF 가 **실제로 요구하는** 종결봉 수 = 정책 요구 ∪ 호출자가 선언한 floor.

    ``floor_bars`` 는 정책 밖 소비자(무기 요구·지표 warm-up·O5 고정 suffix 등)가 각자 선언한
    봉 수다 — 정책이 그들을 알 필요는 없고(계층 역전 방지), 산술만 한 곳에서 한다. 반환값은
    **margin 이 붙기 전**의 순수 요구량이다(아직 닫히지 않은 봉의 여유는 수집 계층 소유).
    """
    floors = tuple(int(value) for value in floor_bars)
    for value in floors:
        if value < 0:
            raise ValueError("window floor bars must be non-negative")
    return max((policy_window_bars(tf), sample_window_bars()) + floors)
