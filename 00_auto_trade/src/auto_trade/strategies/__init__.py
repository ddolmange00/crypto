"""Strategy evidence, specifications, and evaluation contracts."""

from pathlib import Path
from typing import Optional, Tuple

from auto_trade.strategies.confluence import combine_detections
from auto_trade.strategies.detector import DetectionContext, Detector
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.models import (
    AnchorBand,
    AnchorKind,
    EvidenceGroup,
    MicroAnchor,
    OpinionDisposition,
    Side,
    SignalDetection,
    StrategyOpinion,
)
from auto_trade.strategies.registry import StrategyRegistry
from auto_trade.strategies.spec import (
    CandleRequirement,
    FieldValueKind,
    GapPolicy,
    StrategyFieldRequirement,
    StrategySpec,
    StrategyState,
)

__all__ = [
    "AnchorBand",
    "AnchorKind",
    "CandleRequirement",
    "EvidenceGroup",
    "FieldValueKind",
    "GapPolicy",
    "MicroAnchor",
    "OpinionDisposition",
    "Side",
    "SignalDetection",
    "StrategyEvaluator",
    "StrategyOpinion",
    "StrategyRegistry",
    "StrategySpec",
    "StrategyFieldRequirement",
    "StrategyState",
    "combine_detections",
    "DetectionContext",
    "Detector",
]


# ── 무기고 배치 (R1, 2026-09-14) ────────────────────────────────────────────
# 무기 패키지는 F1 ``family_id`` 폴더 아래 산다: ``strategies/<family>/<weapon>``.
# 옛 배치(``weapons/<weapon>`` 한 겹)를 가정하고 디렉터리를 훑던 인구조사(조립·다이얼
# 범위 검사·성적표 스냅샷·데스크 로스터)는 이제 이 세 함수로만 무기를 찾는다 —
# 계열 폴더 이름은 여기 한 곳에만 박힌다.
WEAPON_FAMILY_PACKAGES: Tuple[str, ...] = (
    "breakout",
    "crowding",
    "failed_auction",
    "mean_reversion",
    "trend_resume",
)


def weapon_family_roots() -> Tuple[Path, ...]:
    """무기 패키지를 **직접** 담는 물리 디렉터리들 (계열별 1개)."""
    root = Path(__file__).resolve().parent
    return tuple(root / name for name in WEAPON_FAMILY_PACKAGES)


def weapon_directory(strategy_id: str) -> Optional[Path]:
    """그 무기의 소스 폴더. 어느 계열에도 없으면 ``None``."""
    for family_root in weapon_family_roots():
        candidate = family_root / strategy_id
        if candidate.is_dir():
            return candidate
    return None


def weapon_package_name(strategy_id: str) -> Optional[str]:
    """그 무기의 임포트 이름(``auto_trade.strategies.<family>.<weapon>``) 또는 ``None``."""
    directory = weapon_directory(strategy_id)
    if directory is None:
        return None
    return f"{__name__}.{directory.parent.name}.{strategy_id}"
