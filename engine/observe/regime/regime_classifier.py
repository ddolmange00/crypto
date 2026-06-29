"""engine/observe/regime/regime_classifier.py — 시장 레짐 momentum allow/block 합성 (observe, 2026-06-12).

근거: ``pipeline/board/reports/SYSTEM_DIAGNOSIS_REPORT_2026-06-12.md`` §Part 2 (조건부 EV, 97 paper
close 전수 join, ``scripts/analyze_conditional_ev.py``). 손실은 균일하지 않고 **특정 시장상태에 집중**
된다는 실측:

  손실 sink (차단 후보, §2-2):  up_chop −0.49R(win25%) · funding_neg −0.36R · mid_rvol −0.31R ·
                                TF_mixed −0.25R
  least-bad (허용 후보, §2-2):  OI_up −0.04R(win67%) · trend_aligned −0.11R · high_rvol −0.11R ·
                                down_trend −0.12R · funding_flat −0.12R

  §2-3 수렴 결론:
    나쁜 환경(block): up_chop ∪ mid_rvol ∪ TF_mixed ∪ funding_neg
    좋은 환경(allow): trend_aligned ∩ OI_up ∩ (high_rvol ∨ funding_flat)

본 모듈은 **재계산 엔진이 아니다.** 이미 ``entry_decisions`` context 에 기록 중인 스칼라
(``regime`` 라벨 = regime_cell up_chop/down_trend/… · ``trend_1h``/``trend_4h`` = bullish/bearish ·
``rvol_15m`` · ``funding_rate`` · ``oi_change_pct``)를 **analyze_conditional_ev._features 와 동일한
버킷 경계**로 합성해 단일 ``momentum_verdict``(allow/block/neutral)를 *기록*한다(observe). 기존 3개의
'regime' (혼동 금지):
  - ``regime.py`` classify_regime(1d): bull/range/bear — confluence reasons/표시 소프트 prior(방향 veto 아님).
  - ``regime_cell.py`` tag_regime(1h): up_chop/down_trend/… — 학습 셀 라벨(= 본 모듈의 입력 ``regime``).
  - ``regime_policy.py``: on/neutral/off — grade tier policy.
본 모듈(레짐 *verdict*)은 위 셋 중 어느 것도 산출하지 않던 **다요인 momentum allow/block 합성층**이다.

⚠️ 정직(0-A): 임계 구간은 §Part 2 의 *실측 net-R*(직관 하드코딩 아님)이나 표본 n=97(directional,
통계 확정 아님). ⚠️[방향 재설계 2026-06-15, 도리#1] 2026-06-14 thesis D3 veto 로 승격됐었으나,
**2026-06-15 D3 regime veto 폐기**(regime 은 방향 막지 않음). classify_momentum_verdict 는 이제 다시
*observe 전용* — thesis_builder 가 regime_verdict_fire 를 journal 기록만 하고 veto 안 함. regime
방향영향은 MTF/market_bias 채널로만(regime.score 는 confluence 숫자 score 미가중 — reasons 전용). verdict cohort 재확인은
``scripts/analyze_regime_ev.py`` 로 계속(데이터-게이팅 아닌 관측).

precedence: **block(출혈) 우선** — allow 조건과 block 조건이 동시 성립할 수 있다(예: aligned∩OI_up∩
high_rvol 이지만 funding_neg). 진단이 block 조건을 *손실 집중*으로 규정하므로 risk-first 로 block 을
우선한다. ``allow_conditions_met`` 를 별도 기록해 'would-be-allow 였으나 block' 행을 cohort 가 복원 가능.
"""
from __future__ import annotations

import math
from typing import List, Optional, Sequence

from engine.observe.analysis.hurst import hurst_exponent
from engine.observe.analysis.indicators import adx

# ── 버킷 경계 (analyze_conditional_ev._features 와 동일 — §Part 2 진단이 산출한 그 구간; 직관 아님) ──
# funding sign: pos > +0.00005, neg < −0.00005, else flat (±0.0 → flat).
_FUNDING_POS = 0.00005
_FUNDING_NEG = -0.00005
# OI sign: up > +0.5%, down < −0.5%, else flat.
_OI_UP = 0.5
_OI_DOWN = -0.5
# rvol bucket: <0.8 low / 0.8~1.5 mid(횡보·chop) / ≥1.5 high.
_RVOL_LOW_HI = 0.8
_RVOL_MID_HI = 1.5

# block 트리거 regime 라벨 (§2-2 손실 sink — *측정된* 라벨만; down_chop 은 §Part 2 미측정 → OQ).
_BLOCK_REGIME_LABELS = ("up_chop",)

# 형식적 trend-vs-range 축 임계 (슬라이스 E-2, 설계 §6 — heuristic up_chop 보다 robust한 chop 판별).
# 문헌 표준(직관 아님, 0-A): Wilder ADX(>25 강추세 / <20 횡보), Hurst R/S(>0.55 persistent / <0.45 mean-revert).
_ADX_TREND = 25.0
_ADX_RANGE = 20.0
_HURST_TREND = 0.55
_HURST_RANGE = 0.45
# VR/ER 보강 축 (M-1, 2026-06-22, record-only — Hurst 단기윈도우 불안정 보완). 문헌 prior(0-A, cohort-tunable):
# Kaufman Efficiency Ratio: trend>0.4 / range<0.2. Lo-MacKinlay Variance Ratio: VR>1.2 trend / <0.8 mean-revert.
_ER_TREND = 0.40
_ER_RANGE = 0.20
_ER_WINDOW = 20
_VR_TREND = 1.20
_VR_RANGE = 0.80
_VR_Q = 5
_VR_WINDOW = 40

_UNKNOWN = "?"


def efficiency_ratio(closes: Sequence[float], window: int = _ER_WINDOW) -> Optional[float]:
    """Kaufman Efficiency Ratio = |순변화| / Σ|봉변화| over window ∈ [0,1] (1=완전추세, 0=완전chop).

    폐형식·과거봉만(lookahead 불가). 표본<window+1·경로합 0·non-finite → None.
    """
    n = len(closes)
    if n < window + 1:
        return None
    seg = closes[-(window + 1):]
    net = abs(seg[-1] - seg[0])
    path = sum(abs(seg[i] - seg[i - 1]) for i in range(1, len(seg)))
    if path <= 0.0:
        return None
    er = net / path
    return er if math.isfinite(er) else None


def variance_ratio(closes: Sequence[float], q: int = _VR_Q, window: int = _VR_WINDOW) -> Optional[float]:
    """Lo-MacKinlay Variance Ratio VR(q) = Var(q-기간 로그수익)/(q·Var(1-기간 로그수익)).

    VR>1 추세(양 autocorr) · <1 평균회귀 · ≈1 random walk. 비중첩 q-블록. 폐형식·과거봉만.
    표본부족·var1≤0·비양수 가격·non-finite → None(조용한 날조 금지).
    """
    n = len(closes)
    need = window + 1
    if n < need or q < 2:
        return None
    seg = closes[-need:]
    rets: List[float] = []
    for i in range(1, len(seg)):
        p0, p1 = seg[i - 1], seg[i]
        if not (p0 > 0.0 and p1 > 0.0):
            return None
        rets.append(math.log(p1 / p0))
    m = len(rets)
    if m < q * 2:
        return None
    mean1 = sum(rets) / m
    var1 = sum((r - mean1) ** 2 for r in rets) / m
    if var1 <= 0.0:
        return None
    nb = m // q                                          # 비중첩 q-블록 수
    qrets = [sum(rets[i * q:(i + 1) * q]) for i in range(nb)]
    meanq = sum(qrets) / nb
    varq = sum((r - meanq) ** 2 for r in qrets) / nb
    vr = (varq / q) / var1
    return vr if math.isfinite(vr) else None


def classify_trend_range(
    highs: Sequence[float], lows: Sequence[float], closes: Sequence[float], *, adx_period: int = 14,
) -> Optional[dict]:
    """ADX + Hurst → 'trend'/'range'/'transition' (형식적 trend-vs-range 축, observe).

    설계 §6: 현재 trend-vs-range 분리 부재(heuristic up_chop 라벨만) → up_chop −0.49R chop 출혈을 더
    robust하게 식별하는 *형식적* 축. ADX(추세 강도)·Hurst(지속성) 두 직교 척도가 *합의*하면 그 상태,
    불일치/중간이면 transition. 둘 다 데이터부족(None) → None(조용한 날조 금지, regime_cell 도리).
    행동 무변경 observe(진입결정·verdict·사이징 무관 — ctx 기록만, cohort 가 up_chop 라벨 대비 변별력 비교).
    반환: {trend_range, adx(round2|None), hurst(round3|None)}.
    """
    av = adx(highs, lows, closes, period=adx_period)
    a = av.adx if av is not None else None
    if a is not None and not math.isfinite(a):
        a = None                                         # NaN 캔들 → adx nan 차단(JSONL NaN 오염, Codex S2)
    # Hurst max_lag 적응(Codex S2): hurst_exponent 는 n≥2·max_lag 요구 → live 100봉엔 기본 100 이면 항상 None.
    # max_lag=min(50, n//2) 로 실가동(두 축 합성 복원). n 부족 시 hurst 내부 가드가 None.
    n = len(closes)
    h = hurst_exponent(closes, max_lag=min(50, max(1, n // 2))) if n >= 4 else None
    if h is not None and not math.isfinite(h):
        h = None
    if a is None and h is None:
        return None
    adx_state = None if a is None else (
        "trend" if a > _ADX_TREND else "range" if a < _ADX_RANGE else "transition")
    hurst_state = None if h is None else (
        "trend" if h > _HURST_TREND else "range" if h < _HURST_RANGE else "transition")
    states = [s for s in (adx_state, hurst_state) if s is not None]
    if len(states) == 1:
        trend_range = states[0]                          # 한 축만 가용
    elif states and len(set(states)) == 1:
        trend_range = states[0]                          # 두 축 합의
    else:
        trend_range = "transition"                       # 불일치/중간 = 전이
    # M-1(record-only 보강 축): VR/ER 추가 — 2축 trend_range 는 byte-identical 유지, 4축 합의는 신규 필드.
    er = efficiency_ratio(closes)
    vr = variance_ratio(closes)
    er_state = None if er is None else (
        "trend" if er > _ER_TREND else "range" if er < _ER_RANGE else "transition")
    vr_state = None if vr is None else (
        "trend" if vr > _VR_TREND else "range" if vr < _VR_RANGE else "transition")
    all_states = [s for s in (adx_state, hurst_state, vr_state, er_state) if s is not None]
    if all_states:                                       # 4축 strict-majority, 동수/불일치 → transition
        best = max(set(all_states), key=all_states.count)
        trend_range_4ax = best if all_states.count(best) * 2 > len(all_states) else "transition"
    else:
        trend_range_4ax = None
    return {
        "trend_range": trend_range,
        "adx": round(a, 2) if a is not None else None,
        "hurst": round(h, 3) if h is not None else None,
        "vr": round(vr, 3) if vr is not None else None,
        "er": round(er, 3) if er is not None else None,
        "vr_state": vr_state,
        "er_state": er_state,
        "trend_range_4ax": trend_range_4ax,
    }


def funding_sign(funding_rate) -> str:
    """funding_rate → pos/neg/flat/?  (analyze_conditional_ev._features 와 동일 경계)."""
    if funding_rate is None:
        return _UNKNOWN
    try:
        fr = float(funding_rate)
    except (TypeError, ValueError):
        return _UNKNOWN
    if fr > _FUNDING_POS:
        return "pos"
    if fr < _FUNDING_NEG:
        return "neg"
    return "flat"


def oi_sign(oi_change_pct) -> str:
    """oi_change_pct → up/down/flat/?  (동일 경계 ±0.5)."""
    if oi_change_pct is None:
        return _UNKNOWN
    try:
        oi = float(oi_change_pct)
    except (TypeError, ValueError):
        return _UNKNOWN
    if oi > _OI_UP:
        return "up"
    if oi < _OI_DOWN:
        return "down"
    return "flat"


def rvol_bucket(rvol_15m) -> str:
    """rvol_15m → low/mid/high/?  (경계 [0.8, 1.5]; mid=횡보 chop 구간)."""
    if rvol_15m is None:
        return _UNKNOWN
    try:
        v = float(rvol_15m)
    except (TypeError, ValueError):
        return _UNKNOWN
    if v < _RVOL_LOW_HI:
        return "low"
    if v < _RVOL_MID_HI:
        return "mid"
    return "high"


def trend_align(trend_1h, trend_4h) -> str:
    """trend_1h vs trend_4h → aligned/mixed/?  (analyze_conditional_ev._features 와 동일 규칙).

    값 어휘 = trend_direction_from_candles 출력(bullish/bearish/None). None → '?'.
    aligned: 둘 다 산출됐고 같은 방향. mixed: 둘 다 산출됐고 다름. 한쪽이라도 미상 → '?'.
    """
    t1 = trend_1h if trend_1h not in (None, "") else _UNKNOWN
    t4 = trend_4h if trend_4h not in (None, "") else _UNKNOWN
    if t1 != _UNKNOWN and t4 != _UNKNOWN:
        return "aligned" if t1 == t4 else "mixed"
    return _UNKNOWN


def classify_momentum_verdict(
    *,
    regime_label: Optional[str] = None,
    trend_1h: Optional[str] = None,
    trend_4h: Optional[str] = None,
    rvol_15m=None,
    funding_rate=None,
    oi_change_pct=None,
) -> Optional[dict]:
    """진입 시점 시장상태 스칼라 → momentum allow/block verdict (observe). 산출 불가 시 None.

    입력은 *이미 entry_decisions context 에 기록 중인* 값(추가 시장 호출 0):
      regime_label: regime_cell 라벨(up_chop/down_trend/up_trend/down_chop/…). ctx['regime'].
      trend_1h/trend_4h: trend_direction_from_candles 출력(bullish/bearish/None).
      rvol_15m: 15m relative volume(float). funding_rate/oi_change_pct: float.

    반환 dict:
      regime_label: 입력 라벨(None/'' → '?').
      momentum_verdict: 'allow' | 'block' | 'neutral'.
      block_reasons: 발화한 block 조건들 ⊆ {up_chop, mid_rvol, tf_mixed, funding_neg}.
      allow_conditions_met: trend_aligned ∩ OI_up ∩ (high_rvol ∨ funding_flat) (block 우선과 무관한 원raw).
      inputs: 버킷된 입력(trend_align/rvol_bucket/funding_sign/oi_sign) — cohort stratify 용.

    모든 입력이 미상이면 None(regime_cell 의 '명시적 None' 도리 — 조용한 날조 금지).
    """
    label = regime_label if regime_label not in (None, "", _UNKNOWN) else None
    align = trend_align(trend_1h, trend_4h)
    rvb = rvol_bucket(rvol_15m)
    fsign = funding_sign(funding_rate)
    osign = oi_sign(oi_change_pct)
    # 의미있는 입력이 하나도 없으면(label 미상 + 전 버킷 '?') None — 명시적 미상(regime_cell 도리).
    # raw 입력이 None 인 경우뿐 아니라 malformed scalar(예: 문자열 → 버킷 '?')도 여기서 None 처리(Codex S3).
    if label is None and align == _UNKNOWN and rvb == _UNKNOWN and fsign == _UNKNOWN and osign == _UNKNOWN:
        return None

    block_reasons: List[str] = []
    if label in _BLOCK_REGIME_LABELS:
        block_reasons.append("up_chop")
    if rvb == "mid":
        block_reasons.append("mid_rvol")
    if align == "mixed":
        block_reasons.append("tf_mixed")
    if fsign == "neg":
        block_reasons.append("funding_neg")

    # allow(좋은 환경, §2-3): 추세정렬 ∩ OI상승 ∩ (고rvol ∨ funding평탄). block 동시성과 독립한 raw 충족.
    allow_conditions_met = (
        align == "aligned" and osign == "up" and (rvb == "high" or fsign == "flat")
    )

    if block_reasons:               # block 우선(출혈 집중 = risk-first)
        verdict = "block"
    elif allow_conditions_met:
        verdict = "allow"
    else:
        verdict = "neutral"

    return {
        "regime_label": label if label is not None else _UNKNOWN,
        "momentum_verdict": verdict,
        "block_reasons": block_reasons,
        "allow_conditions_met": allow_conditions_met,
        "inputs": {
            "trend_align": align,
            "rvol_bucket": rvb,
            "funding_sign": fsign,
            "oi_sign": osign,
        },
    }


__all__ = [
    "classify_momentum_verdict",
    "classify_trend_range",
    "funding_sign",
    "oi_sign",
    "rvol_bucket",
    "trend_align",
]
