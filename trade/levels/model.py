"""trade/levels/model.py — S/R 레벨 좌표 dataclass 4종 (SSOT 타입).

engine/observe/analysis/sr_levels.py 에서 로직 무변경 이동(trade-rebuild Wave 1 S1).
GradedZone·TFLevels·SRLevelMap·StyleSR — 전부 frozen. GradedZone.density 는 duck-type 별칭 property.
알고리즘 본체(build_*·selector·_cluster 등)는 trade/levels/api.py.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple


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


__all__ = ["GradedZone", "TFLevels", "SRLevelMap", "StyleSR"]
