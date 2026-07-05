"""engine/decide/grade/win_prior.py — EV Stage-2 셋업별 승률 prior + 소표본 shrinkage (2026-07-05).

EV = p_win×RR − (1−p_win)×1R (entry_quality_score) 의 p_win 을 **셋업 유형별로 차등** 추정한다.

## 자료조사 근거 (2026-07-05 investigate — 외부 이론 = 내부 primitive 수렴)
- **shrinkage 공식** = `p_win = prior + (raw − prior)·n/(n+k)`. n→0 이면 이론 prior, n→∞ 이면 실측.
  다출처 합의: Sukhov Beta-Binomial `(α+k)/(α+β+n)`(2026) · Baker & McHale(2013, peer-reviewed
  *Decision Analysis* "parameter uncertainty → shrink bet") · credibility theory(Bühlmann `Z·X̄+(1−Z)·μ`,
  Z=n/(n+k)) · 내부 `effective_breadth.shrunk_ic`(`IC·n/(n+k)`) — **전부 동일 형태**.
- **셋업 base-rate**(forexmechanics·quant-signals 합의): 추세추종/돌파 = low WR(30–45%)·high RR(2–10),
  평균회귀/역추세 = high WR(55–70%)·low RR(0.5–1.5). breakeven WR = 1/(1+RR).
- **과추정 함정**(Baker-McHale 적대검증): raw 승률 그대로 = out-of-sample 저하 → shrinkage 필수.

## 설계 판정 (실측 검증 2026-07-05)
- 실측 표본 극빈(engine n<35, n≥20 = venue별 4~5개)이고 대부분 과거 -EV 시기(끝물·저변동) →
  **이론 prior 주도(k 크게, 실측 약가중)**. 표본 쌓이고 진입품질 개선되면 자동으로 실측 수렴.
- 직관 하드코딩 금지(0-A): prior·k 전부 문헌 base-rate + env 노출 + forward 보정 대상(동결 아님).
- **승률 SSOT = engine_health(build_learning_positions net-R)** — Kelly W 와 동일 소스(이원화 방지).
- **셋업 유형 SSOT = regime_side_gate._TREND_FOLLOWING**(손-재정의 금지, thesis_builder._is_trend_following
  과 동일 집합). 이진(추세추종/나머지)이 base-rate 문헌과 정합 — 세분화는 표본 축적 후 shrinkage 가 자동.

순수 함수(계산 only) — 진입 배선(is_negative_ev p_win 주입)은 Stage-2 슬라이스 2(정책급, 2-lens 후).
"""
from __future__ import annotations

import os
from typing import Optional


def _env_float(key: str, default: float) -> float:
    raw = os.getenv(key)
    if raw is None or raw == "":
        return default
    try:
        v = float(raw)
        return v if v == v else default   # NaN 거부
    except (TypeError, ValueError):
        return default


def _clamp01(p: float) -> float:
    return min(max(float(p), 1e-6), 1.0 - 1e-6)


def prior_trend() -> float:
    """추세추종/돌파 셋업 이론 승률 prior (문헌 low WR 30-45% 보수 중앙값)."""
    return _clamp01(_env_float("CRYPTO_EV_PRIOR_TREND", 0.40))


def prior_revert() -> float:
    """평균회귀/역추세/기타 셋업 이론 승률 prior (문헌 high WR 55-70% 보수 하단)."""
    return _clamp01(_env_float("CRYPTO_EV_PRIOR_REVERT", 0.55))


def is_trend_following(engine: str) -> bool:
    """셋업 유형 판정 — regime_side_gate._TREND_FOLLOWING SSOT 재사용(손-재정의 금지)."""
    try:
        from engine.execute.execution.regime_side_gate import _TREND_FOLLOWING
        return str(engine or "") in _TREND_FOLLOWING
    except Exception:  # noqa: BLE001 — SSOT 조회 실패 시 보수적으로 non-trend(revert prior)
        return False


def setup_win_prior(engine: str) -> float:
    """셋업 유형별 이론 승률 prior. 추세추종=prior_trend, 나머지=prior_revert."""
    return prior_trend() if is_trend_following(engine) else prior_revert()


def shrink_k(trade_style: str = "") -> float:
    """credibility shrinkage 상수 k (클수록 이론 prior 지배). 문헌 시작점: Sukhov scalp 10/swing 30,
    shrunk_ic 50. **대표님 2026-07-05 판정 = 이론 prior 주도**(실측이 과거 -EV 시기·극빈이라 저신뢰) →
    상향. 기본 swing 150/scalp 70: probe k-스윕상 주력 ZoneScenario(n81 raw0.407) breakeven 1.0(현행
    동등=조임 해소)·실측 35% 반영(이론 65% 주도). 표본 재축적되면 n↑로 자동 실측 수렴. env 보정(섀도우
    관찰 후 하향 가능) — 동결 아님(0-A, forward)."""
    s = str(trade_style or "").lower()
    if "scalp" in s:
        return _env_float("CRYPTO_EV_SHRINK_K_SCALP", 70.0)
    return _env_float("CRYPTO_EV_SHRINK_K", 150.0)


def shrunk_p_win(engine: str, trade_style: str,
                 raw_win_rate: Optional[float], n: Optional[int]) -> float:
    """셋업별 shrunk 승률 = prior + (raw − prior)·n/(n+k). 실측 부족(raw None or n≤0) → 이론 prior.

    ⭐ SSOT 수렴: 이 식은 effective_breadth.shrunk_ic 와 동형(prior만 0→setup base-rate). raw_win_rate·n 은
    호출부가 engine_health(build_learning_positions) 에서 주입 — Kelly W 와 동일 소스(이원화 방지)."""
    prior = setup_win_prior(engine)
    if raw_win_rate is None or n is None or n <= 0:
        return prior
    try:
        raw = float(raw_win_rate)
        nn = float(n)
    except (TypeError, ValueError):
        return prior
    if not (0.0 <= raw <= 1.0) or nn <= 0:
        return prior
    k = shrink_k(trade_style)
    return _clamp01(prior + (raw - prior) * nn / (nn + k))


__all__ = [
    "prior_trend", "prior_revert", "is_trend_following",
    "setup_win_prior", "shrink_k", "shrunk_p_win",
]
