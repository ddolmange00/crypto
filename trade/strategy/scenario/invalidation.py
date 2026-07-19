"""OWNER Phase C1 — InvalidationSpec → structural_sl 실현.

SL = 전략 논지가 깨지는 지점(무효화). 스타일 %·감정 컷 아님.
순수 모델 + 가격 실현 헬퍼. 주문 X.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple


# kind 상수
KIND_STRUCTURAL_SWING = "structural_swing"   # 스윙 저/고 너머
KIND_LEVEL_BREAK = "level_break"             # 지지/저항 이탈
KIND_ATR_BUFFER = "atr_buffer"               # 앵커 − k·ATR
KIND_OWN_LEVEL = "own_level"                 # 엔진 자기 좌표
KIND_THESIS_COND = "thesis_condition"        # 비가격(TTL·레짐·MSS)


@dataclass(frozen=True)
class InvalidationSpec:
    """무효화 규칙 객체. 최소 price_stop 또는 conditions 1개."""

    kind: str
    side: str
    anchor: float = 0.0           # 참조 가격(레벨·스윙)
    buffer: float = 0.0           # 절대 버퍼 또는 ATR 배수 해석은 tf/메타
    tf: str = ""                  # 참조 TF 힌트
    price_stop: Optional[float] = None  # 실현된 구조 SL (있으면 권위)
    conditions: tuple = ()        # 비가격 조건 라벨
    strategy_id: str = ""
    reason: str = ""

    def as_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["conditions"] = list(self.conditions)
        return d


def realize_price_stop(
    *,
    side: str,
    kind: str,
    anchor: float,
    buffer: float = 0.0,
    atr: float = 0.0,
    explicit_stop: Optional[float] = None,
) -> Optional[float]:
    """규칙 → 가격 stop. explicit_stop 우선."""
    if explicit_stop is not None:
        try:
            s = float(explicit_stop)
            if math.isfinite(s) and s > 0:
                return s
        except (TypeError, ValueError):
            pass
    try:
        a = float(anchor)
        buf = float(buffer or 0.0)
        atr_v = float(atr or 0.0)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(a) and a > 0):
        return None
    side_l = str(side or "").strip().lower()
    # buffer 해석: atr>0 이고 |buf|≤10 이면 ATR 배수, 아니면 절대가격 버퍼
    abs_buf = abs(buf)
    if atr_v > 0 and 0 < abs_buf <= 10.0:
        abs_buf = abs_buf * atr_v
    if side_l in ("long", "buy"):
        stop = a - abs_buf if abs_buf > 0 else a
        return float(stop) if stop > 0 else None
    if side_l in ("short", "sell"):
        stop = a + abs_buf if abs_buf > 0 else a
        return float(stop) if stop > 0 else None
    return None


def build_invalidation_spec(
    *,
    side: str,
    structural_sl: float,
    kind: str = KIND_STRUCTURAL_SWING,
    anchor: Optional[float] = None,
    buffer: float = 0.0,
    tf: str = "",
    strategy_id: str = "",
    conditions: Optional[List[str]] = None,
    reason: str = "",
) -> Optional[InvalidationSpec]:
    """structural_sl 이 이미 있으면 그것을 price_stop 으로 고정."""
    try:
        sl = float(structural_sl)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(sl) and sl > 0):
        return None
    side_l = str(side or "").strip().lower()
    if side_l in ("buy",):
        side_l = "long"
    elif side_l in ("sell",):
        side_l = "short"
    anc = float(anchor) if anchor is not None else sl
    conds = tuple(conditions or ())
    if not conds:
        # 가격 + 비가격 기본(TTL·레짐) — OWNER §3-2
        conds = ("price_stop", "ttl_expired", "regime_collapse")
    return InvalidationSpec(
        kind=str(kind or KIND_STRUCTURAL_SWING),
        side=side_l,
        anchor=anc,
        buffer=float(buffer or 0.0),
        tf=str(tf or ""),
        price_stop=sl,
        conditions=conds,
        strategy_id=str(strategy_id or ""),
        reason=str(reason or ""),
    )


def price_invalidated(
    *,
    side: str,
    mark: float,
    price_stop: Optional[float],
) -> bool:
    """가격 무효화 여부."""
    if price_stop is None:
        return False
    try:
        m = float(mark)
        s = float(price_stop)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(m) and m > 0 and math.isfinite(s) and s > 0):
        return False
    side_l = str(side or "").strip().lower()
    if side_l in ("long", "buy"):
        return m <= s
    if side_l in ("short", "sell"):
        return m >= s
    return False


def non_price_invalidated(
    *,
    conditions: Any = None,
    elapsed_min: float = 0.0,
    ttl_min: float = 0.0,
    trend_phase: Any = None,
    side: Any = None,
) -> Tuple[bool, str]:
    """OWNER C1 비가격 무효 조건 런타임.

    conditions 라벨:
      · price_stop — 가격은 별도 경로
      · ttl_expired — elapsed ≥ ttl
      · regime_collapse — 추세 소진/반전 확정으로 논지 붕괴
      · counter_flip — 확정 역방향 플립
    미지 라벨은 무시(fail-open).
    """
    conds = list(conditions or ())
    if not conds:
        # 기본 부착: price_stop only — 여기선 비가격 없음
        return False, ""
    labels = {str(c).strip().lower() for c in conds if c}
    if "ttl_expired" in labels and ttl_min > 0 and elapsed_min >= ttl_min:
        return True, "ttl_expired"
    if trend_phase is not None and labels & {"regime_collapse", "counter_flip", "thesis_condition"}:
        try:
            exh = bool(getattr(trend_phase, "is_exhaustion", False))
            phase = str(getattr(trend_phase, "phase", "") or "").lower()
            rev = str(getattr(trend_phase, "reversal_kind", "") or "").lower()
            rev_dir = str(getattr(trend_phase, "reversal_direction", "") or "").lower()
            side_l = str(side or "").lower()
            if "regime_collapse" in labels or "thesis_condition" in labels:
                if exh and phase in ("distribution", "capitulation"):
                    return True, "regime_collapse_exhaustion"
            if "counter_flip" in labels or "thesis_condition" in labels:
                if rev == "confirmed":
                    if side_l in ("long", "buy") and "bearish" in rev_dir:
                        return True, "counter_flip_bearish"
                    if side_l in ("short", "sell") and "bullish" in rev_dir:
                        return True, "counter_flip_bullish"
        except Exception:  # noqa: BLE001
            pass
    return False, ""


def invalidation_from_dict(d: Any) -> Optional[InvalidationSpec]:
    if not isinstance(d, dict):
        return None
    try:
        kind = str(d.get("kind") or KIND_STRUCTURAL_SWING)
        side = str(d.get("side") or "")
        sl = d.get("price_stop")
        if sl is None:
            return None
        return build_invalidation_spec(
            side=side,
            structural_sl=float(sl),
            kind=kind,
            anchor=d.get("anchor"),
            buffer=float(d.get("buffer") or 0.0),
            tf=str(d.get("tf") or ""),
            strategy_id=str(d.get("strategy_id") or ""),
            conditions=list(d.get("conditions") or []),
            reason=str(d.get("reason") or ""),
        )
    except (TypeError, ValueError):
        return None


__all__ = [
    "KIND_STRUCTURAL_SWING",
    "KIND_LEVEL_BREAK",
    "KIND_ATR_BUFFER",
    "KIND_OWN_LEVEL",
    "KIND_THESIS_COND",
    "InvalidationSpec",
    "realize_price_stop",
    "build_invalidation_spec",
    "price_invalidated",
    "non_price_invalidated",
    "invalidation_from_dict",
]
