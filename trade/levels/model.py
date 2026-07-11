"""trade/levels/model.py — S/R 레벨 좌표 dataclass 4종 (SSOT 타입).

engine/observe/analysis/sr_levels.py 에서 로직 무변경 이동(trade-rebuild Wave 1 S1).
GradedZone·TFLevels·SRLevelMap·StyleSR — 전부 frozen. GradedZone.density 는 duck-type 별칭 property.
알고리즘 본체(build_*·selector·_cluster 등)는 trade/levels/api.py.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, Sequence, Tuple

# ── family → 증거 등급(tier) 매핑 (D2, trade-rebuild Wave 1 S3 — 라벨만, 거동 무변경) ──────────────
# T1(=1) 메커니즘 근거: swing(프랙탈 구조), key(PDH/PDL·PWH/PWL 기관참조), round(Osler 2000 주문 클러스터).
# T2(=2) 구조-개연: vpvr(POC/VAH/VAL 거래량 노드 — 실재하나 예측 edge 비용후 미검증, research Track B 주제4).
# T3(=3) folklore: fib(골든포켓 — peer-reviewed 부정 DeepSupp 0.449 하위권, research Track B).
# ⚠️ 이 매핑은 *라벨*일 뿐 — selector/anchor 자격/강도 로직은 tier 를 소비하지 않는다(M5 Park-Irwin 후).
_FAMILY_TIER: Dict[str, int] = {
    "swing": 1,
    "key": 1,
    "round": 1,
    "vpvr": 2,
    "fib": 3,
}
# 미지 family 는 최약 등급으로 보수 처리(min() 이 최강을 고르므로, 미지가 zone 을 거짓 강화하지 않게).
_UNKNOWN_FAMILY_TIER = 3
# family 없는(비정상) zone 의 tier — 필드 default(0="미산출")과 동일.
_NO_FAMILY_TIER = 0


def tier_for_families(families: Sequence[str]) -> int:
    """zone tier = min(소속 families 의 tier) — 최강 증거 기준(D2).

    한 zone 이 swing(T1)+fib(T3) 처럼 혼합이면 최강 증거(min=1)로 라벨. 미지 family 는 T3(최약)로 보수.
    families 가 비면 0(미산출) — GradedZone.family_density>=1 이라 정상 경로엔 안 옴(방어).
    """
    tiers = [_FAMILY_TIER.get(str(f), _UNKNOWN_FAMILY_TIER) for f in (families or ())]
    return min(tiers) if tiers else _NO_FAMILY_TIER


@dataclass(frozen=True)
class GradedZone:
    """한 TF 의 S/R band + 강도 raw feature (가중치 미적용 — cohort 가 변별)."""
    tf: str
    center: float
    lo: float
    hi: float
    role: str                  # "support" | "resistance" | "straddle"(현재가 관통)
    prominence_atr: float      # 주변 윈도 반대극값 대비 솟은 폭 / ATR_TF (swing 기여 max)
    touch_count: int           # 가격이 band±tol 안으로 들어온 봉 수(재테스트 횟수)
    volume_at_level: float     # touch 봉 거래량 합
    family_density: int        # 서로 다른 source family 수(swing/vpvr/fib/key/round)
    age_bars: int              # 마지막 touch 이후 경과 봉 수(작을수록 신선)
    width_atr: float           # (hi-lo)/ATR_TF
    families: Tuple[str, ...]
    n_levels: int              # raw 기여 레벨 수
    tier: int = 0              # D2 증거 등급 라벨(min family tier; 0=미산출). 거동 무변경 — selector 미소비.

    @property
    def density(self) -> int:
        """ZoneMap.Zone duck-type 소비자(compute_expected_net_r getattr(zone,'density',0)) 호환 별칭.
        GradedZone 의 1차 신뢰도 = family_density. silent 0 degrade 차단(B3b S3)."""
        return self.family_density


@dataclass(frozen=True)
class TFLevels:
    tf: str
    atr: float
    supports: Tuple[GradedZone, ...]      # center 내림차순(가까운 순 아님 — 선택은 build 에서)
    resistances: Tuple[GradedZone, ...]


@dataclass(frozen=True)
class SRLevelMap:
    current_price: float
    by_tf: Dict[str, TFLevels] = field(default_factory=dict)


@dataclass(frozen=True)
class StyleSR:
    """스타일 참조 TF 들에서 고른 최근접 S/R (진입좌표·카드 SSOT)."""
    tfs: Tuple[str, ...]
    nearest_support: Optional[GradedZone]
    nearest_resistance: Optional[GradedZone]


__all__ = ["GradedZone", "TFLevels", "SRLevelMap", "StyleSR", "tier_for_families"]
