"""IMP-055: Tier-aware microstructure scorer.

BTC / Major-alt / Small-alt 각 계층별로 다른 마이크로스트럭처 가중치와
하드블록 정책을 적용한다.

계층별 전략 근거:
  BTC tier:
    - Binance BTC orderbook 깊이 최고 (bid/ask 각 수억 USDT) → OBI 신뢰도 최상
    - 펀딩비가 전체 시장 센티멘트 기준지표 → 풀 웨이트
    - OBI+TFI 컨플루언스 → 최대 ±10 점 (base=6, boost=4)
    - 하드블록: OBI가 강하게 역방향일 때만 진입 차단

  Major-alt tier (ETH/SOL/XRP/BNB):
    - Orderbook BTC 대비 1/3~1/5 유동성 → OBI 단독 신뢰 낮음
    - OBI+TFI 컨플루언스 동의 시에만 boost 적용
    - 펀딩비 웨이트 0.7× (알트 특유 노이즈 감안)
    - 최대 ±7 점 (base=5, boost=2)
    - 하드블록: OBI+TFI 양쪽 모두 역방향 + strength≥0.5 → 진입 차단

  Small-alt tier:
    - 호가창 얇아 OBI 스푸핑 빈번 → OBI 단독 무효화
    - 펀딩비 극단값(≥0.05%)만 의미 있음
    - LSR (long/short ratio) 와 청산 캐스케이드가 가장 신뢰도 높음
    - 최대 ±5 점 (base=4, boost=1)
    - 하드블록: 극단 펀딩 + LSR 역방향 동시 발생 시만

공개 API:
    score_micro_by_tier(micro, tier) → (score_delta, reason, side_pref)
    check_micro_hard_block(micro, tier, signal_side) → bool
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping, Optional, Tuple

from engine.signal.tier_classifier import TIER_BTC, TIER_MAJOR_ALT, TIER_SMALL_ALT

__all__ = ("score_micro_by_tier", "check_micro_hard_block")


# ── 계층별 파라미터 ────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class _TierMicroConfig:
    base_max: int           # 단순 net_strength × base_max
    boost_max: int          # OBI+TFI 컨플루언스 추가 boost 상한
    obi_hard_block_thresh: float   # 역방향 OBI strength 이상이면 하드블록 (0=비활성)
    require_tfi_for_hard_block: bool  # 하드블록에 TFI 동의 필요 여부
    funding_weight: float   # 펀딩비 방향 조정 가중치 (1.0=풀, 0.7=70%)
    extreme_funding_only: bool  # True → is_extreme 때만 funding 신호 반영


_TIER_CONFIGS: dict[str, _TierMicroConfig] = {
    TIER_BTC: _TierMicroConfig(
        base_max=6,
        boost_max=4,
        obi_hard_block_thresh=0.40,    # OBI strength ≥ 0.40 역방향 → 하드블록
        require_tfi_for_hard_block=False,  # BTC: OBI 단독으로도 블록 가능
        funding_weight=1.0,
        extreme_funding_only=False,
    ),
    TIER_MAJOR_ALT: _TierMicroConfig(
        base_max=5,
        boost_max=2,
        obi_hard_block_thresh=0.50,    # 더 높은 임계값 요구
        require_tfi_for_hard_block=True,   # OBI+TFI 모두 역방향이어야 블록
        funding_weight=0.7,
        extreme_funding_only=False,
    ),
    TIER_SMALL_ALT: _TierMicroConfig(
        base_max=4,
        boost_max=1,
        obi_hard_block_thresh=0.0,     # OBI 하드블록 비활성 (스푸핑 위험)
        require_tfi_for_hard_block=True,
        funding_weight=0.5,
        extreme_funding_only=True,     # 극단 펀딩만 반영
    ),
}


def _env_flag(name: str, default: bool = True) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _safe_float(val: object, fallback: float = 0.0) -> float:
    try:
        return float(val or 0.0)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback


def _get_signal_fields(sub: object) -> Tuple[str, float]:
    """(signal_side, strength) 추출 — sub가 dict 또는 None 허용."""
    if not isinstance(sub, Mapping):
        return "neutral", 0.0
    side = str(sub.get("signal_side", "neutral"))
    strength = _safe_float(sub.get("strength"))
    return side, strength


# ── 공개 함수: score_micro_by_tier ────────────────────────────────────────────

def score_micro_by_tier(
    micro: Mapping[str, object],
    tier: str,
) -> Tuple[int, str, str]:
    """계층별 마이크로스트럭처 점수 델타 계산.

    Parameters
    ----------
    micro:
        ``MicrostructureSignal.fetch_all()`` 결과 dict.
    tier:
        "btc" / "major_alt" / "small_alt".

    Returns
    -------
    (score_delta, reason, side_pref)
        score_delta: 롱 기준 양수=유리, 음수=불리 (±base_max + ±boost_max 범위)
        reason     : 로그용 단문 이유
        side_pref  : "long" / "short" / "neutral"
    """
    if not isinstance(micro, Mapping):
        return 0, "", "neutral"

    cfg = _TIER_CONFIGS.get(tier, _TIER_CONFIGS[TIER_SMALL_ALT])

    net_side = str(micro.get("net_side", "neutral"))
    net_strength = _safe_float(micro.get("net_strength"))

    obi_sub = micro.get("obi")
    tfi_sub = micro.get("tfi")
    funding_sub = micro.get("funding")
    lsr_sub = micro.get("long_short_ratio")

    obi_side, obi_str = _get_signal_fields(obi_sub)
    tfi_side, tfi_str = _get_signal_fields(tfi_sub)
    funding_side, funding_str = _get_signal_fields(funding_sub)

    # ── Small-alt: extreme_funding_only 보정 ─────────────────────────────────
    if cfg.extreme_funding_only and isinstance(funding_sub, Mapping):
        if not funding_sub.get("is_extreme", False):
            # 극단 아닌 펀딩은 neutral 처리
            funding_side = "neutral"
            funding_str = 0.0

    # ── Major-alt: 펀딩비 웨이트 감쇠 ───────────────────────────────────────
    funding_str_adj = funding_str * cfg.funding_weight

    # ── net_strength → base_delta ─────────────────────────────────────────────
    if net_side == "long":
        base_delta = int(round(net_strength * cfg.base_max))
    elif net_side == "short":
        base_delta = -int(round(net_strength * cfg.base_max))
    else:
        base_delta = 0

    # ── OBI+TFI 컨플루언스 boost ─────────────────────────────────────────────
    confluence_ok = (obi_side == tfi_side and obi_side in ("long", "short"))
    boost_extra = 0
    boost_tag = ""
    if confluence_ok:
        combined = min(1.0, (obi_str + tfi_str) / 2.0)
        boost_extra = int(round(combined * cfg.boost_max))
        if obi_side == "short":
            boost_extra = -boost_extra
        boost_tag = f" +OBI/TFI({obi_side})"

    total_delta = base_delta
    if confluence_ok and obi_side == "long":
        total_delta += max(0, boost_extra)
    elif confluence_ok and obi_side == "short":
        total_delta += min(0, boost_extra)

    # 범위 제한
    cap = cfg.base_max + cfg.boost_max
    total_delta = max(-cap, min(cap, total_delta))

    # ── reason 조합 ──────────────────────────────────────────────────────────
    if total_delta != 0:
        reason = f"micro[{tier}] net={net_side}({net_strength:.2f}){boost_tag}"
    else:
        reason = ""

    side_pref = net_side if net_side in ("long", "short") else (
        obi_side if confluence_ok else "neutral"
    )

    return total_delta, reason, side_pref


# ── 공개 함수: check_micro_hard_block ─────────────────────────────────────────

def check_micro_hard_block(
    micro: Mapping[str, object],
    tier: str,
    signal_side: str,
) -> bool:
    """마이크로스트럭처 기반 하드블록 여부.

    Parameters
    ----------
    micro:
        ``MicrostructureSignal.fetch_all()`` 결과.
    tier:
        심볼 계층.
    signal_side:
        진입 방향 ("long" / "short").

    Returns
    -------
    True → 진입 차단. False → 통과.

    계층별 정책:
      BTC:
        OBI strength ≥ thresh 이고 OBI 방향이 signal_side 반대 → 차단.
      Major-alt:
        OBI+TFI 둘 다 역방향 + 각 strength ≥ thresh → 차단.
      Small-alt:
        극단 펀딩(is_extreme) + LSR 역방향 동시 발생 → 차단.
    """
    if not _env_flag("CRYPTO_MICROSTRUCTURE_ENABLED", default=True):
        return False
    if not isinstance(micro, Mapping):
        return False

    cfg = _TIER_CONFIGS.get(tier, _TIER_CONFIGS[TIER_SMALL_ALT])
    btc_obi_thresh = _env_float(
        "CRYPTO_MICRO_HARD_BLOCK_BTC_OBI",
        max(cfg.obi_hard_block_thresh, 0.60) if tier == TIER_BTC else cfg.obi_hard_block_thresh,
    )
    major_obi_thresh = _env_float(
        "CRYPTO_MICRO_HARD_BLOCK_MAJOR_OBI",
        max(cfg.obi_hard_block_thresh, 0.60) if tier == TIER_MAJOR_ALT else cfg.obi_hard_block_thresh,
    )
    major_tfi_thresh = _env_float("CRYPTO_MICRO_HARD_BLOCK_MAJOR_TFI", 0.45)
    opposite = "short" if signal_side == "long" else "long"

    # ── BTC: OBI 단독 하드블록 ────────────────────────────────────────────────
    if tier == TIER_BTC and cfg.obi_hard_block_thresh > 0:
        obi_side, obi_str = _get_signal_fields(micro.get("obi"))
        if obi_side == opposite and obi_str >= btc_obi_thresh:
            return True

    # ── Major-alt: OBI+TFI 동시 역방향 블록 ──────────────────────────────────
    elif tier == TIER_MAJOR_ALT and cfg.obi_hard_block_thresh > 0:
        obi_side, obi_str = _get_signal_fields(micro.get("obi"))
        tfi_side, tfi_str = _get_signal_fields(micro.get("tfi"))
        if (
            obi_side == opposite and tfi_side == opposite
            and obi_str >= major_obi_thresh
            and tfi_str >= major_tfi_thresh
        ):
            return True

    # ── Small-alt: 극단 펀딩 + LSR 역방향 ────────────────────────────────────
    elif tier == TIER_SMALL_ALT:
        funding_sub = micro.get("funding")
        lsr_sub = micro.get("long_short_ratio")
        if isinstance(funding_sub, Mapping) and funding_sub.get("is_extreme", False):
            funding_side, _ = _get_signal_fields(funding_sub)
            lsr_side, lsr_str = _get_signal_fields(lsr_sub)
            # 펀딩이 역방향이고 LSR도 역방향이면 차단
            if funding_side == opposite and lsr_side == opposite and lsr_str > 0:
                return True

    return False
