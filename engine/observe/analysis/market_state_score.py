"""engine/observe/analysis/market_state_score.py — 6 직교그룹 시장상태 Score (순수, observe-only).

시장분석(Observe) A→A' 슬라이스 C. 설계 SSOT = MARKET_ANALYSIS_OBSERVE_REDESIGN.md §2.2·§3.
박사패널(퀀트+contract, 2026-06-20) 압박검증 합의.

## 왜 (D1 결함)
`confluence.analyze_snapshot` 의 라이브 `.score` 는 **수동 가산상수**(50 + multi_tf×12 + market_bias×0.35
+ orderbook±12 + ichimoku + vwap±15) = 설계 D1(임의 스케일 합산 → 큰 숫자 지배). 본 모듈은 같은 sub-신호를
**정규화 → 6 직교그룹 → 그룹내 denoise / 그룹간 등가중(honest-cap) → |Score|·√BR_eff·shrunk_IC** 로 *옳게*
합쳐 신규 observe 필드로 emit. **라이브 .score 는 불변**(20+ 시그널엔진이 .score→grade→leverage 로 소비 —
AUC>0.55 검정 전까지 enforce 금지, 설계 §9④).

## 도리 정합
- **observe-only**: 어떤 소비자도 본 필드를 안 읽음(.score/block_*/sizing 무관). codex 확인 권장(결합 구조).
- **market_conviction ≠ learning_loop conviction**: 본 conviction 은 *시장상태 진단*. engine_profile.
  compute_conviction(슬라이스 D, learning_loop)와 별개 — 혼동·배선 금지.
- per-snapshot(rolling 버퍼 없음) → **threshold-anchor 정규화**(rolling-z 는 후행 = signal_normalize 버퍼 필요).
- 수치 = 문헌/규약 prior(0-A, IC-reweightable) — 각 ref 에 confidence 주석.
- OI(open interest)는 **방향 부호 미정**(standalone) → 직관 부호 박지 않음(0-A) → 본 슬라이스 Score 제외(후행 IC).
- market_bias.score(G6)는 macro+liquidity+vol 합성. **slice-C2(2026-06-20) 해결**: G6 입력 = `macro_only_score`
  (us_indices/macro_events/earnings/speech만, liquidity[funding/OI=G4 raw 중복]·volatility_context[gate] 제외)
  → funding 이 G4 raw 에만 들어가 G4↔G6 이중계산(br_eff/coverage 인플레, 구 Codex 슬라이스C S2) 제거. 호출부
  (confluence._safe_market_state)가 macro_only_score 전달, component_reports 부재 시 full score 폴백.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from engine.observe.analysis.effective_breadth import (
    br_eff,
    rho_bar_from_groups,
    conviction as _conviction,
)

# ── 정규화 ref prior (문헌/규약 — forward-IC 보정 대상, 동결 아님) ────────────────────────────────
_MTF_REF = 3.0          # established: multi_timeframe.weighted_score ∈ [-3,3]
_ICHI_REF = 6.0         # weak_shadow_tune: ichimoku 단측 최대 bonus ~6
_FUND_EXTREME = 0.003   # established: CRYPTO_EXTREME_FUNDING_THRESHOLD(0.3%/8h)
_LSR_REF = 1.0          # weak_shadow_tune: crowd LSR 1.0=중립, ±1.0=극단(심볼별 baseline 상이→후행 percentile)
_BASIS_REF = 0.001      # weak_shadow_tune: perp-spot 0.1% premium 앵커
_MICRO_REF = 10.0       # established: micro_score ±10 cap
_INTRADAY_REF = 3.0     # weak_shadow_tune: intraday session bonus 폭(약 IC, time-of-day)
_VWAP_SIGMA_REF = 2.0   # established 형태: gap 2σ → z=1.0
_MACRO_REF = 50.0       # weak_shadow_tune: market_bias.score ∈ [-100,100], 50=의미임계(2·50=100→z=1.0)

_IC_PRIOR = 0.03        # 측정 전 등가중 prior(1/N). effective_breadth 동형.
# ρ̄ prior(intra 0.8 / cross 0.1) SSOT = effective_breadth.rho_bar_from_groups (블록구조 정합).
_N_GROUPS = 6           # G1~G6 (coverage 분모)

# orderbook enum → signed [-1,1] (threshold-anchor: base=0.5, strong=1.0)
_ORDERBOOK_MAP: Dict[str, float] = {
    "strong_buy": 1.0, "buy": 0.5, "neutral": 0.0, "sell": -0.6, "strong_sell": -1.0,
}


def _finite(v: object) -> Optional[float]:
    """float 변환 + None/NaN/inf → None(결측)."""
    if v is None:
        return None
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _clamp_signed(v: float) -> float:
    return max(-1.0, min(1.0, v))


def _z_anchor(x: object, ref: float, *, invert: bool = False) -> Optional[float]:
    """threshold-anchor signed: x=ref→±0.5, x=2·ref→±1.0, clip[-1,1]. None/NaN→None.
    invert=True: 부호 반전(군중 극단=contrarian)."""
    f = _finite(x)
    if f is None or ref <= 0:
        return None
    z = _clamp_signed(f / (2.0 * ref))
    return -z if invert else z


def _btc_anchor_z(v: object) -> Optional[float]:
    """BTC trend_confidence 는 이미 [-1,1] signed → ref 스케일 없이 clamp만. None/NaN→None."""
    f = _finite(v)
    return None if f is None else _clamp_signed(f)


_CVD_Z_REF = 1.0   # spot-perp CVD 괴리 z 앵커: |z|=1σ→±0.5, |z|=2σ→±1.0 (z 는 이미 robust σ단위)


def maxpain_distance_now(max_pain_strike: object, mark_price: object) -> Optional[float]:
    """(mark − max_pain)/mark × 100 — *현재가* 기준 max-pain 거리%(부호=MaxPainResult.distance_pct SSOT:
    +=mark>maxpain=하방핀). 캐시된 strike(느림=옵션OI) + 현재 mark 로 재계산 — Codex S2: 캐시 distance 는
    캐시시점 spot 기준이라 TTL(600s) 내 현재가 이동 시 부호 stale·반전. None/비유한/≤0 → None."""
    s = _finite(max_pain_strike)
    m = _finite(mark_price)
    if s is None or m is None or s <= 0 or m <= 0:
        return None
    return (m - s) / m * 100.0


_MAXPAIN_REF = 2.0   # max-pain distance%: |dist|=2%→±1.0(pin strong 임계). spot>maxpain(+dist)=하방핀=bearish.


def _maxpain_g5(distance_pct: object, expiry_days: object, ref: float = _MAXPAIN_REF) -> Optional[float]:
    """G5 옵션 max-pain pin → [-1,1]. spot>maxpain(+dist)=하방 자석=bearish(G5 −) / spot<maxpain(−dist)=상방(+).
    만기≤3d + |dist|≥1% 일 때만(pin_pressure weak → None, honest-cap). 부호=MaxPainResult.distance_pct SSOT."""
    d = _finite(distance_pct)
    e = _finite(expiry_days)
    if d is None or e is None or ref <= 0:
        return None
    if e > 3.0 or abs(d) < 1.0:        # 만기 멀거나 spot≈maxpain → 자석 약함(미present)
        return None
    return _clamp_signed(-d / ref)     # +dist(하방핀)→bearish(−), −dist(상방핀)→bullish(+)


def _cvd_z_signed(div: object, z: object, ref: float = _CVD_Z_REF) -> Optional[float]:
    """G3 spot-perp CVD 신호: 방향=div 부호(+spot흡수=bullish/−분산=bearish), 크기=|z| 앵커.
    ⚠️ z=(div−median)/MAD 라 z 부호≠div 부호 가능(baseline median≠0) → SpotPerpCVD 엔진처럼
    div·z **동부호**일 때만 채택(모호=None honest-cap). z 부호로 방향 잡으면 군중추종 반전 재앙."""
    d = _finite(div)
    zz = _finite(z)
    if d is None or zz is None or ref <= 0:
        return None
    if d > 0 and zz > 0:
        return _clamp_signed(abs(zz) / (2.0 * ref))      # spot 흡수 → bullish(+)
    if d < 0 and zz < 0:
        return -_clamp_signed(abs(zz) / (2.0 * ref))     # spot 분산 → bearish(−)
    return None   # 부호 불일치(모호) → 미present(honest-cap)


def _funding_z(funding_pct: object, funding_rate: object) -> Optional[float]:
    """funding G4 신호: self-relative percentile 우선(설계 §6 — baseline-aware), 없으면 절대 funding_rate.
    percentile 100=자기-극단 양funding(crowded long)→contrarian bearish(invert). 50=중립→0. 둘 다 None→None."""
    fp = _finite(funding_pct)
    if fp is not None:
        return _clamp_signed(-(fp - 50.0) / 50.0)   # 100→-1(crowded long, 약세), 0→+1(crowded short, 강세)
    return _z_anchor(funding_rate, _FUND_EXTREME, invert=True)   # 폴백: 절대임계


def _group_mean(zs: List[Optional[float]]) -> Optional[float]:
    """그룹내 denoise: present 신호 등가중 평균(IC₀ 동일→가중 상쇄). 전부 결측→None."""
    present = [z for z in zs if z is not None and math.isfinite(z)]
    if not present:
        return None
    return _clamp_signed(sum(present) / len(present))


def _same_sign(z: float, s: float) -> bool:
    return (z > 0 and s > 0) or (z < 0 and s < 0)


@dataclass(frozen=True)
class MarketStateResult:
    """6그룹 결합 결과 (observe). 라이브 .score 와 별개 척도(∈[-1,1], 혼동 방지)."""
    score: float = 0.0                  # ∈[-1,1] sign=방향 |·|=강도
    group_scores: Dict[str, float] = field(default_factory=dict)  # present 그룹만 {"G1":..}
    conviction: float = 0.0             # |Score|·√BR_eff·IC₀ (진단 — learning_loop conviction 아님)
    br_eff: float = 0.0
    n_active: int = 0
    rho_bar: float = 0.0
    coverage: float = 0.0               # present_groups / 6


def compute_market_state_score(
    *,
    mtf_weighted_score: object = None,      # G1 — multi_timeframe.weighted_score [-3,3]
    ichi_long_bonus: object = 0,            # G1 — ichimoku 롱 bonus
    ichi_short_bonus: object = 0,           # G1 — ichimoku 숏 bonus
    intraday_long_bonus: object = None,     # G2 — intraday session(약)
    orderbook_signal: object = None,        # G3 — orderbook enum
    vwap_gap_in_sigma: object = None,       # G3 — VWAP 괴리(σ)
    micro_score: object = None,             # G3 — microstructure ±10
    cvd_divergence: object = None,          # G3 — spot-perp CVD 괴리 div(방향: +흡수=bullish/−분산=bearish)
    cvd_divergence_z: object = None,        # G3 — CVD 괴리 robust z(극단성; div·z 동부호만 채택)
    funding_rate: object = None,            # G4 — funding(contrarian, invert) — 절대 폴백
    funding_pct: object = None,             # G4 — funding self-relative percentile(우선, 설계 §6)
    long_short_ratio: object = None,        # G4 — crowd LSR(contrarian, invert)
    basis_pct: object = None,               # G4 — perp-spot premium
    maxpain_distance_pct: object = None,    # G5 — Deribit max-pain (spot-maxpain)/spot×100 (+=하방핀)
    maxpain_expiry_days: object = None,     # G5 — max-pain 만기일수(≤3d 만 pin active)
    market_bias_score: object = None,       # G6 — market_bias.score [-100,100] (macro 합성)
    btc_trend_confidence: object = None,    # G6 — BTC 다중TF anchor [-1,1] (cross-asset; 알트만, BTC 자신 제외)
) -> MarketStateResult:
    """sub-신호 primitive → 6그룹 시장상태 Score (순수, 부작용 0, 전 인자 None-safe).

    G2 약함(intraday만)·G5 max-pain pin(①-갭3, BTC/ETH 만·pin active 시)·OI 제외(부호 미정) → honest-cap
    흡수(coverage 보통 ~4-6/6). 라이브 .score 미변경.
    """
    il = _finite(ichi_long_bonus) or 0.0
    ish = _finite(ichi_short_bonus) or 0.0
    lsr = _finite(long_short_ratio)
    ob = _ORDERBOOK_MAP.get(str(orderbook_signal or "").lower()) if orderbook_signal is not None else None

    by_group: Dict[str, List[Optional[float]]] = {
        "G1": [_z_anchor(mtf_weighted_score, _MTF_REF),
               _z_anchor(il - ish, _ICHI_REF) if (il or ish) else None],
        "G2": [_z_anchor(intraday_long_bonus, _INTRADAY_REF) if intraday_long_bonus is not None else None],
        "G3": [ob, _z_anchor(vwap_gap_in_sigma, _VWAP_SIGMA_REF), _z_anchor(micro_score, _MICRO_REF),
               _cvd_z_signed(cvd_divergence, cvd_divergence_z)],
        "G4": [_funding_z(funding_pct, funding_rate),   # percentile 우선, 절대 폴백(슬라이스 E-3)
               _z_anchor(lsr - 1.0, _LSR_REF, invert=True) if lsr is not None else None,
               _z_anchor(basis_pct, _BASIS_REF)],
        # G5 Options: ①-갭3 max-pain pin(Deribit BTC/ETH, cache-only read). pin weak/미가용 → None(honest-cap).
        "G5": [_maxpain_g5(maxpain_distance_pct, maxpain_expiry_days)],
        # G6 Macro/Cross-asset: market_bias(macro 합성) + BTC anchor(다중TF, 이미 [-1,1] signed → 직접 clamp).
        "G6": [_z_anchor(market_bias_score, _MACRO_REF), _btc_anchor_z(btc_trend_confidence)],
    }
    group_means = {g: _group_mean(zs) for g, zs in by_group.items()}
    present = {g: m for g, m in group_means.items() if m is not None}
    if not present:
        return MarketStateResult()   # fresh(공유 singleton mutable hazard 회피, Codex S2)
    score = _clamp_signed(sum(present.values()) / len(present))
    coverage = len(present) / _N_GROUPS

    if abs(score) < 1e-9:
        return MarketStateResult(score=0.0, group_scores={g: round(m, 4) for g, m in present.items()},
                                 coverage=coverage)

    all_z = [z for zs in by_group.values() for z in zs if z is not None and math.isfinite(z)]
    n_active = sum(1 for z in all_z if _same_sign(z, score))
    groups_firing = sum(
        1 for zs in by_group.values()
        if any(z is not None and math.isfinite(z) and _same_sign(z, score) for z in zs)
    )
    # 블록구조 ρ̄: 개별신호 N(n_active)과 그룹수 G(groups_firing)를 동일 블록모델로 묶어
    # 그룹내 중복신호를 정당히 할인(구 이진 0.1/0.8 → N/ρ̄ 척도 정합, A1 보완 2026-06-21).
    rho_bar = rho_bar_from_groups(n_active, groups_firing)
    return MarketStateResult(
        score=score,
        group_scores={g: round(m, 4) for g, m in present.items()},
        conviction=_conviction(abs(score), n_active, rho_bar, _IC_PRIOR),
        br_eff=br_eff(n_active, rho_bar),
        n_active=n_active,
        rho_bar=rho_bar,
        coverage=coverage,
    )


__all__ = ["MarketStateResult", "compute_market_state_score"]
