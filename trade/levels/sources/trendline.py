"""trade/levels/sources/trendline.py — 빗각(사선/추세선) 자동 검출 (trade-rebuild Wave 1 S3).

입력      → 확정봉 캔들(closed only; forming-drop 은 상류 market_data._closed_candles IMP-250 이 담당) + tf + atr.
알고리즘  → ①log(price) 공간에서 스윙 피벗(engine.observe.analysis.indicators.find_swing_highs/lows 재사용 —
             재구현 금지; 피벗은 right-confirmation 필요 → 마지막 _SWING_RIGHT 봉은 피벗 불가 = lookahead-free)
           ②support 후보 = 피벗 low 들에 최소자승 seed slope → slope 수치 최적화(하드 제약: 선이 *모든* low
             아래 = 비관통; b=min_i(log_low_i − m·i) 로 최강 지지선). resistance = 미러(모든 high 위).
           ③터치 = |log(price) − 선| ≤ tol(= _TOL_K×ATR/price 상대화) 인 봉 수, 터치 ≥ _MIN_TOUCHES 만 유효.
출력      → List[Trendline](kind/slope/intercept/touches/tf/anchor_bar_ts/current_value + value_at(bar_index)→price).
배선 전략 → S7 `TrendlineBounce` 엔진(빗각 터치 반등 리테스트)이 이 소스를 소비(engine native 좌표).
             ⛔ GradedZone/SR map 편입 금지 — 사선·동적 레벨(y=slope·t+b, fire 시점마다 변동)이라 수평 밴드
             구조에 억지 편입 시 latent coupling(§3-J, research Track B 주제1 ⚠️구조 주의). 독립 API 로만 산출.
증거 등급 → T3 folklore. 검출 알고리즘은 practitioner 성숙(neurotrader888 계열)이나 유효 임계('3터치')·예측력은
             peer-reviewed 부재 + Yıldırım 2019(IEEE UBMYK) 부정. 파라미터 전부 미검증 prior(아래 상수 참조).

numpy 가용 시 polyfit seed(1.26.4 확인), 부재 시 순수 python 최소자승 폴백 — 둘 다 동일 closed-form OLS.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from engine.observe.analysis.indicators import find_swing_highs, find_swing_lows

try:  # numpy 가용 시 polyfit seed(가용 확인: python3 -c "import numpy" → 1.26.4). 부재 시 순수 python 폴백.
    import numpy as _np
except Exception:  # noqa: BLE001 — numpy 미설치 환경에서도 순수 python OLS 로 동작
    _np = None

# ── 파라미터: 전부 미검증 prior — 페이퍼 성적/랜덤레벨 대조(Park-Irwin)로 자체 확정 대상(0-A, load-bearing 금지) ──
_SWING_LEFT = 3          # 피벗 프랙탈 좌폭(봉). fib.py(3,3)와 정합.
_SWING_RIGHT = 3         # 피벗 프랙탈 우폭(봉) — right-confirmation → 마지막 3봉은 피벗 불가(lookahead-free 근거).
_MIN_TOUCHES = 3         # 유효 추세선 최소 터치 수. folklore(문헌 표준 부재, research Track B 주제1) — 미검증.
_TOL_K = 0.5             # 터치 band = _TOL_K × ATR (상대화 tol_log = _TOL_K×ATR/price). 미검증 prior.
_MIN_BARS = 20           # 의미 있는 선 fit 최소 봉 수. 미검증 prior.
_SLOPE_SPAN_UNITS = 1.0  # slope 탐색 폭(±, per-bar log 변동 단위 배수). 미검증 prior.
_SLOPE_STEPS = 41        # slope 탐색 격자 수(홀수 → seed 포함). 미검증 prior.


@dataclass(frozen=True)
class Trendline:
    """빗각(사선) 추세선 — log(price) 공간 선형. value_at(bar_index)→price 로 임의 봉의 선값 조회."""
    kind: str                # "support" | "resistance"
    slope: float             # log(price) 기울기 / 봉
    intercept: float         # bar_index=0 에서의 log(price)
    touches: int             # tol 이내 독립 터치 클러스터 수(연속 접촉봉=1터치, ≥ _MIN_TOUCHES)
    tf: str
    anchor_bar_ts: object    # 최초 피벗(앵커) 봉의 timestamp
    current_value: float     # 현재봉(마지막 확정봉) 기준 선값(price)
    n_bars: int              # fit 에 사용한 총 봉 수

    def value_at(self, bar_index: int) -> float:
        """bar_index(0 = 가장 오래된 봉) 에서의 선값(price). log 공간 선형 → exp."""
        return math.exp(self.slope * float(bar_index) + self.intercept)


def _linfit_numpy(xs: Sequence[float], ys: Sequence[float]) -> Optional[Tuple[float, float]]:
    """numpy.polyfit 1차 fit. 실패(degenerate/LinAlg)/비유한 → None(순수 python 폴백 신호)."""
    try:
        m, b = _np.polyfit(_np.asarray(xs, dtype=float), _np.asarray(ys, dtype=float), 1)
    except Exception:  # noqa: BLE001 — degenerate 입력 → None 반환 후 순수 python 폴백
        return None
    if math.isfinite(m) and math.isfinite(b):
        return float(m), float(b)
    return None


def _linfit(xs: Sequence[float], ys: Sequence[float]) -> Optional[Tuple[float, float]]:
    """1차 최소자승 (slope, intercept). numpy.polyfit 우선(가용 시), 부재/실패 시 순수 python closed-form.

    반환 None = 점 부족(<2) 또는 x 분산 0(수직 — 기울기 불정). degree-1 OLS 는 두 경로 동일 결과.
    """
    n = len(xs)
    if n < 2:
        return None
    if _np is not None:
        fit = _linfit_numpy(xs, ys)
        if fit is not None:
            return fit
    # 순수 python 최소자승(numpy 부재/실패 폴백; degree-1 closed-form OLS).
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    var_x = sum((x - mean_x) ** 2 for x in xs)
    if var_x <= 0:
        return None
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    m = cov / var_x
    b = mean_y - m * mean_x
    if not (math.isfinite(m) and math.isfinite(b)):
        return None
    return m, b


def _fit_one(pivot_idx: Sequence[int], log_prices: Sequence[float], all_log: Sequence[float],
             kind: str, tol_log: float) -> Optional[Tuple[float, float, int, int]]:
    """한 방향(support/resistance) 최적 추세선 → (slope, intercept, touches, anchor_idx) 또는 None.

    support: 선이 *모든* log_low 아래(비관통). b(m)=min_i(log_low_i − m·i) → 최강 지지선(가장 binding 한 low 접).
    resistance: 선이 *모든* log_high 위. b(m)=max_i(log_high_i − m·i).
    slope 탐색 = seed(피벗 최소자승) ± _SLOPE_SPAN_UNITS 단위 격자, 피벗 잔차제곱합 최소 선택.
    """
    if len(pivot_idx) < 2:
        return None
    piv_x = [float(i) for i in pivot_idx]
    piv_y = [float(log_prices[i]) for i in pivot_idx]
    seed = _linfit(piv_x, piv_y)
    if seed is None:
        return None
    seed_m = seed[0]
    n = len(all_log)
    # per-bar log 변동 단위(탐색 폭 스케일). 0 이면(무변동) seed 만 평가.
    unit = (max(all_log) - min(all_log)) / max(1, n - 1)
    if unit <= 0:
        candidate_slopes = [seed_m]
    else:
        span = _SLOPE_SPAN_UNITS * unit
        step = (2.0 * span) / (_SLOPE_STEPS - 1)
        candidate_slopes = [seed_m - span + step * k for k in range(_SLOPE_STEPS)]

    best: Optional[Tuple[float, float, float]] = None  # (err, slope, intercept)
    for m in candidate_slopes:
        offsets = [all_log[i] - m * i for i in range(n)]
        # 비관통: support 는 선 ≤ 모든 low(b=min offset); resistance 는 선 ≥ 모든 high(b=max offset).
        b = min(offsets) if kind == "support" else max(offsets)
        err = sum((piv_y[j] - (m * piv_x[j] + b)) ** 2 for j in range(len(piv_x)))
        if best is None or err < best[0]:
            best = (err, m, b)
    if best is None:
        return None
    _, slope, intercept = best

    # 터치: |log(price) − 선| ≤ tol_log 인 **독립 클러스터** 수 — 연속 접촉봉은 1터치로 계수.
    # (봉 수 계수는 선에 붙어 기는 구간을 이중계상해 "3회 독립 테스트" prior 와 괴리 — quant REFUTE S2 교정)
    touches = 0
    prev_touch = False
    for i in range(n):
        is_touch = abs(all_log[i] - (slope * i + intercept)) <= tol_log
        if is_touch and not prev_touch:
            touches += 1
        prev_touch = is_touch
    if touches < _MIN_TOUCHES:
        return None
    anchor_idx = int(pivot_idx[0])
    return slope, intercept, touches, anchor_idx


def detect_trendlines(candles: Sequence[object], tf: str, atr: float) -> List[Trendline]:
    """확정봉 캔들 → 유효 빗각 추세선(support/resistance 각 최대 1개). GradedZone 편입 안 함(독립 산출).

    가드: 봉 부족(<_MIN_BARS)·atr≤0·비양수 가격 → []. lookahead-free(피벗 right-confirmation + 상류 forming-drop).
    """
    cc = list(candles or [])
    n = len(cc)
    out: List[Trendline] = []
    if n < _MIN_BARS or not (isinstance(atr, (int, float)) and math.isfinite(atr)) or atr <= 0:
        return out

    highs = [float(getattr(c, "high", 0.0) or 0.0) for c in cc]
    lows = [float(getattr(c, "low", 0.0) or 0.0) for c in cc]
    closes = [float(getattr(c, "close", 0.0) or 0.0) for c in cc]
    if any(h <= 0 for h in highs) or any(l <= 0 for l in lows):
        return out  # 비양수 가격(로그 불가) → 산출 불가(fail-soft, div/log 오류 원천 차단).
    ref = closes[-1] if closes and closes[-1] > 0 else highs[-1]
    if ref <= 0:
        return out
    tol_log = _TOL_K * atr / ref

    log_high = [math.log(h) for h in highs]
    log_low = [math.log(l) for l in lows]

    sup_pivots = find_swing_lows(lows, _SWING_LEFT, _SWING_RIGHT)
    res_pivots = find_swing_highs(highs, _SWING_LEFT, _SWING_RIGHT)

    sup = _fit_one(sup_pivots, log_low, log_low, "support", tol_log)
    if sup is not None:
        slope, intercept, touches, anchor_idx = sup
        out.append(Trendline(
            kind="support", slope=slope, intercept=intercept, touches=touches, tf=tf,
            anchor_bar_ts=getattr(cc[anchor_idx], "timestamp", None),
            current_value=math.exp(slope * (n - 1) + intercept), n_bars=n,
        ))

    res = _fit_one(res_pivots, log_high, log_high, "resistance", tol_log)
    if res is not None:
        slope, intercept, touches, anchor_idx = res
        out.append(Trendline(
            kind="resistance", slope=slope, intercept=intercept, touches=touches, tf=tf,
            anchor_bar_ts=getattr(cc[anchor_idx], "timestamp", None),
            current_value=math.exp(slope * (n - 1) + intercept), n_bars=n,
        ))
    return out


__all__ = ["Trendline", "detect_trendlines"]
