"""trade/levels/sources/liquidation.py — 청산 클러스터 투영 (A계열, trade-rebuild Wave 1 S3).

입력      → symbol · mark_price · open_interest(유효성 게이트) · funding_rate.
알고리즘  → A계열 전방 투영(research Track B 주제3): 레버리지 버킷 L∈{5,10,25,50,100,125} 별로
             long 청산가·short 청산가 산출. ⚠️ 청산가 수식은 research 의 근사(P×(1∓1/L))가 아니라
             프로젝트 SSOT `engine.risk.risk.liquidation_gate.estimate_isolated_liquidation_price`
             (Binance 격리 one-way 닫힌형: long=P(1−1/L)/(1−mmr), short=P(1+1/L)/(1+mmr))을 *재사용*
             한다(0-A — 재정의 금지, risk 게이트와 단일 SSOT). mmr = 심볼별 실측표
             `config.settings.LIQ_GATE_MMR_BY_SYMBOL_DEFAULT` 재사용(미지 심볼 = 보수 폴백 _FALLBACK_MMR).
             funding 부호로 방향 가중(양수 funding=롱 과밀→아래쪽 롱청산 가중).
출력      → List[LiqCluster](price, side, leverage, weight). side = 청산당하는 포지션 방향.
배선 전략 → 소비 예정 = Wave 2 `LiquidationRecover`·`Tier1LiquidationReentry` 레벨 컨텍스트 주입(전략층 개서).
             ⛔ SR family 편입/단독 anchor 금지 — T2 score-only(강도 가산만).
증거 등급 → T2. 추정 모델(실 레버리지 분포 비공개·버킷 가중 균등 가정 미검증) — T2 score-only, 단독 anchor 금지.
             B계열(forceOrder 실측 binning)은 데이터 수집기 부재로 미구현(공개 REST 미제공·paper 모드 WS off,
             lead probe 판정) — 수집기 신설은 infra wave 등록. T1 round-number 와 co-locate 시 보너스가 가장
             방어가능(Osler 메커니즘 부분 재유도, research Track B 주제3).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional

from config.settings import LIQ_GATE_MMR_BY_SYMBOL_DEFAULT
from engine.risk.risk.liquidation_gate import estimate_isolated_liquidation_price

# ── 파라미터: 미검증 prior — B계열 실측 확보 전까지 load-bearing 금지(0-A). ──
# 레버리지 버킷(research A계열 표준). 버킷별 가중 = 균등(1.0) 가정 = 미검증(실 leverage 분포 비공개).
_LEVERAGE_BUCKETS = (5, 10, 25, 50, 100, 125)
# 미지 심볼 보수 폴백 MMR = config.settings.liq_gate_mmr default(CRYPTO_LIQ_GATE_MMR 기본 0.01, 미지 알트 보수 상한).
_FALLBACK_MMR = 0.01
# funding → 방향 편향 gain: |funding|(예: ±0.003) × gain → bias 크기(±0.15). 미검증 prior.
_FUNDING_BIAS_GAIN = 50.0
# bias 클램프 상한(<1 보장 → 반대편 가중 (1−bias)>0). 미검증 prior.
_FUNDING_BIAS_CAP = 0.5
# 버킷 기본 가중(균등 가정). 미검증 prior.
_BASE_BUCKET_WEIGHT = 1.0


@dataclass(frozen=True)
class LiqCluster:
    """한 레버리지 버킷의 투영 청산 클러스터. side = 청산당하는 포지션 방향(long=아래·short=위)."""
    price: float
    side: str            # "long" | "short"
    leverage: int
    weight: float        # 상대 강도(균등 버킷 × funding 방향편향; T2 score-only, 미검증 스케일)


def _resolve_mmr(symbol: str) -> float:
    """심볼별 실측 MMR(config SSOT 재사용). 미지 심볼 = 보수 폴백."""
    return LIQ_GATE_MMR_BY_SYMBOL_DEFAULT.get(str(symbol or "").upper(), _FALLBACK_MMR)


def _funding_bias(funding_rate: Optional[float]) -> float:
    """funding → 방향 편향값 b ∈ [−cap, +cap]. 양수(롱 과밀) → +b → 롱청산 가중↑·숏청산 가중↓."""
    if funding_rate is None or not (isinstance(funding_rate, (int, float)) and math.isfinite(funding_rate)):
        return 0.0
    raw = _FUNDING_BIAS_GAIN * float(funding_rate)
    return max(-_FUNDING_BIAS_CAP, min(_FUNDING_BIAS_CAP, raw))


def project_liq_clusters(symbol: str, mark: float, open_interest: Optional[float],
                         funding_rate: Optional[float]) -> List[LiqCluster]:
    """레버리지 버킷별 long/short 청산가 투영 → List[LiqCluster]. SR family 편입 안 함(독립 산출·T2 score-only).

    가드:
    - mark≤0/비유한 → [](좌표 산출 불가).
    - open_interest 가 명시적으로 ≤0(포지션 없음) → [](청산 대상 부재). None(OI 미상)이면 진행 —
      OI 는 유효성 게이트로만 쓴다(per-bucket OI 가중 = B계열 데이터 필요, 미구현). raw OI 를 weight 에
      곱하지 않는다(uncalibrated 매그니튜드 주입 방지, 0-A).
    """
    out: List[LiqCluster] = []
    if not (isinstance(mark, (int, float)) and math.isfinite(mark)) or mark <= 0:
        return out
    if open_interest is not None:
        if not (isinstance(open_interest, (int, float)) and math.isfinite(open_interest)) or open_interest <= 0:
            return out  # 명시적 무포지션 → 청산 대상 없음

    mmr = _resolve_mmr(symbol)
    bias = _funding_bias(funding_rate)      # +면 롱 과밀
    long_w = max(0.0, _BASE_BUCKET_WEIGHT * (1.0 + bias))   # 롱청산 가중(양수 funding 에서↑)
    short_w = max(0.0, _BASE_BUCKET_WEIGHT * (1.0 - bias))  # 숏청산 가중

    for lev in _LEVERAGE_BUCKETS:
        long_liq = estimate_isolated_liquidation_price(mark, lev, "long", mmr)
        if long_liq is not None and long_liq > 0:
            out.append(LiqCluster(price=float(long_liq), side="long", leverage=lev, weight=long_w))
        short_liq = estimate_isolated_liquidation_price(mark, lev, "short", mmr)
        if short_liq is not None and short_liq > 0:
            out.append(LiqCluster(price=float(short_liq), side="short", leverage=lev, weight=short_w))
    return out


__all__ = ["LiqCluster", "project_liq_clusters"]
