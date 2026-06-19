"""AB-0026 / IMP-377 D1 — ATR-percentile 변동성 상태 (vol-state) 분류기.

주인님 "시장따라 동적 수치" + "100/100 손절 방지"의 키스톤.
per-symbol ATR(14)/price 를 직전 lookback 봉 분포에서 percentile 화 →
4-state(CALM/NORMAL/ELEVATED/PANIC) 분류. threshold_resolver 가 이 state 로
atr_sl/tp·grade·vol_mult 를 곱연산 동적화한다(고정 SL 의 calm 과넓음·panic 과좁음 교정).

순수 결정론 모듈 — 부작용 없음, lookahead 없음(종가 확정봉만, 미래 인덱싱 0).
macro_regime_provider(글로벌 US-macro risk regime)와 **직교**: 이건 per-symbol 변동성.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence

from engine.observe.analysis.technical import true_ranges

# 상태 라벨
CALM = "calm"
NORMAL = "normal"
ELEVATED = "elevated"
PANIC = "panic"
UNKNOWN = "unknown"

# percentile 경계 (0~100)
_P_CALM = 25.0
_P_NORMAL = 70.0
_P_ELEVATED = 85.0
# vol-of-vol(최근 분산) 불안정 임계 percentile (연구 §3 = >90, 보수적 = 상위10%만 동결)
_VOV_HIGH_PCT = 90.0

_DEFAULT_ATR_PERIOD = 14
_DEFAULT_LOOKBACK = 100
_VOV_WINDOW = 10  # vol-of-vol 산출 최근 창
_MIN_SAMPLE = 20  # Codex S3: prior 분포 표본 부족 시 분류 보류(신규상장 오분류 방지)


@dataclass(frozen=True)
class VolState:
    state: str               # calm | normal | elevated | panic | unknown
    atr_pct: float           # 현재 ATR/price (0 = 산출불가)
    percentile: float        # 0~100, lookback 분포 내 현재 atr_pct 순위
    vol_of_vol_high: bool     # 최근 변동성 분산이 상위(레짐전이 의심)
    sample: int              # 사용한 atr_pct 표본수

    @property
    def is_calm(self) -> bool:
        return self.state == CALM

    @property
    def is_panic(self) -> bool:
        return self.state == PANIC

    @property
    def is_high(self) -> bool:
        return self.state in (ELEVATED, PANIC)


_UNKNOWN = VolState(UNKNOWN, 0.0, 50.0, False, 0)


def _percentile_rank(values: Sequence[float], target: float) -> float:
    """target 이 values 분포에서 차지하는 percentile (0~100). values 비면 50."""
    if not values:
        return 50.0
    below = sum(1 for v in values if v < target)
    equal = sum(1 for v in values if v == target)
    # midrank: below + equal/2
    return 100.0 * (below + equal / 2.0) / len(values)


def _atr_pct_series(candles: Sequence[object], atr_period: int) -> List[float]:
    """각 봉의 ATR(atr_period, simple rolling mean of TR)/close 시계열.

    true_ranges 는 len = n-1 (index i = candles[i+1] 의 TR). close 정렬 위해 candles[i+1].
    """
    trs = true_ranges(candles)
    if len(trs) < atr_period:
        return []
    out: List[float] = []
    clist = list(candles)
    for end in range(atr_period, len(trs) + 1):
        window = trs[end - atr_period:end]
        atr = sum(window) / atr_period
        # trs[end-1] 은 candles[end] 의 TR → 같은 봉 close 로 정규화
        close = float(getattr(clist[end], "close", 0.0) or 0.0)
        if close > 0 and atr >= 0:
            out.append(atr / close)
    return out


def compute_vol_state(
    candles: Sequence[object],
    *,
    atr_period: int = _DEFAULT_ATR_PERIOD,
    lookback: int = _DEFAULT_LOOKBACK,
) -> VolState:
    """candles → VolState. 데이터 부족이면 state=unknown(factor 중립).

    순수함수. 입력은 종가 확정봉만(caller 책임).
    """
    if not candles or len(candles) < atr_period + 2:
        return _UNKNOWN
    series = _atr_pct_series(candles, atr_period)
    if len(series) < 2:
        return _UNKNOWN

    current = series[-1]
    # Codex S3: "직전 lookback 분포"는 current 자신을 제외(prior only).
    prior = series[:-1]
    window = prior[-lookback:] if len(prior) > lookback else prior
    if len(window) < _MIN_SAMPLE:  # 표본 부족 → 분류 보류(factor 중립)
        return _UNKNOWN
    pct = _percentile_rank(window, current)

    if pct <= _P_CALM:
        state = CALM
    elif pct <= _P_NORMAL:
        state = NORMAL
    elif pct <= _P_ELEVATED:
        state = ELEVATED
    else:
        state = PANIC

    # vol-of-vol: 최근 _VOV_WINDOW atr_pct 의 표준편차를, 가능한 rolling std 분포와 비교.
    vov_high = False
    if len(series) >= _VOV_WINDOW + 5:
        stds: List[float] = []
        for end in range(_VOV_WINDOW, len(series) + 1):
            w = series[end - _VOV_WINDOW:end]
            mean = sum(w) / len(w)
            var = sum((x - mean) ** 2 for x in w) / len(w)
            stds.append(var ** 0.5)
        if len(stds) >= 2:
            cur_std = stds[-1]
            prior_stds = stds[:-1]  # Codex S3: current 제외(prior 분포 기준)
            std_window = prior_stds[-lookback:] if len(prior_stds) > lookback else prior_stds
            if len(std_window) >= _MIN_SAMPLE:
                vov_high = _percentile_rank(std_window, cur_std) > _VOV_HIGH_PCT

    return VolState(
        state=state,
        atr_pct=round(current, 6),
        percentile=round(pct, 2),
        vol_of_vol_high=vov_high,
        sample=len(window),
    )
