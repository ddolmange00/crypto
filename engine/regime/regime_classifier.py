"""engine/analysis/regime_classifier.py — 시장 레짐 momentum allow/block 합성 (observe, 2026-06-12).

근거: ``pipeline/improvements/SYSTEM_DIAGNOSIS_REPORT_2026-06-12.md`` §Part 2 (조건부 EV, 97 paper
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
  - ``regime.py`` classify_regime(1d): bull/range/bear — confluence 방향 게이트.
  - ``regime_cell.py`` tag_regime(1h): up_chop/down_trend/… — 학습 셀 라벨(= 본 모듈의 입력 ``regime``).
  - ``regime_policy.py``: on/neutral/off — grade tier policy.
본 모듈(레짐 *verdict*)은 위 셋 중 어느 것도 산출하지 않던 **다요인 momentum allow/block 합성층**이다.

⚠️ 정직(0-A): 임계 구간은 §Part 2 의 *실측 net-R*(직관 하드코딩 아님)이나 표본 n=97(directional,
통계 확정 아님). **라이브 cohort 재확인 전 잠정.** 본래 observe(기록 전용)였으나 —
**2026-06-14 부터 ``classify_momentum_verdict`` 는 ``engine/signal/thesis_builder.py`` D3 가
fire-시점 fresh-recompute 로 *소비하여 zone-scenario 진입을 veto*(주문 차단)한다 — 대표님 키스톤
지시(생각→주문, ADA 처방)로 sanctioned-enforce 승격.** 즉 본 모듈은 더는 순수 observe 가 아니라
*진입 게이트 입력*이다. (단 entry_decisions 기록 경로 자체는 여전히 observe; enforce 는 thesis_builder
D3 가 추세추종 엔진+fresh snapshot 한정으로 적용.) verdict 임계 cohort 재확인은
``scripts/analyze_regime_ev.py`` 로 계속.

precedence: **block(출혈) 우선** — allow 조건과 block 조건이 동시 성립할 수 있다(예: aligned∩OI_up∩
high_rvol 이지만 funding_neg). 진단이 block 조건을 *손실 집중*으로 규정하므로 risk-first 로 block 을
우선한다. ``allow_conditions_met`` 를 별도 기록해 'would-be-allow 였으나 block' 행을 cohort 가 복원 가능.
"""
from __future__ import annotations

from typing import List, Optional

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

_UNKNOWN = "?"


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
    "funding_sign",
    "oi_sign",
    "rvol_bucket",
    "trend_align",
]
