"""Correlation guard — 고상관 종목 동시 진입 차단.

Phase D (2026-05-23) — Multi-symbol 확장.

목적
- 같은 방향 (LONG/SHORT) 으로 고상관 (default ρ ≥ 0.80) 종목 동시 보유 시
  분산 효과가 없으므로 신규 진입 차단.
- 예: BTCUSDT LONG 보유 중 ETHUSDT LONG 진입 시도 → 차단.

토글
- env ``CRYPTO_CORRELATION_GUARD_ENABLED=0`` → 항상 (False, "disabled") 반환
- env ``CRYPTO_CORRELATION_BLOCK_THRESHOLD`` 임계 override (기본 0.80)

상관 데이터
- 정적 기본 매트릭스 (2026-05 기준 1y 일봉 수익률 ρ).
- 운영 중 실시간 갱신은 별도 trigger (현재는 정적 fallback 만 사용).
- 등록되지 않은 페어는 ρ=None → **차단 안 함**(is_correlated_entry_blocked 는 rho is not None 일 때만
  비교. 0.5 가정 같은 대체값 없음 — 미등록=보수적 무차단이 기본).

근거
- BTC/ETH ρ ≈ 0.85 (Coingecko 2024-2025 1y)
- BTC/대형 알트 평균 ρ ≈ 0.75~0.90
- 미드캡 알트는 BTC 보다 알트끼리 ρ 더 높은 경향
"""

from __future__ import annotations

import os
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple

# 정적 상관 매트릭스 — symmetric. 미등록 쌍은 None.
# 출처: 1y 일봉 close-to-close 수익률 Pearson ρ (2025년 기준 안정 추정값).
_DEFAULT_CORRELATION: Dict[Tuple[str, str], float] = {
    # BTC core
    ("BTCUSDT", "ETHUSDT"):   0.85,
    ("BTCUSDT", "SOLUSDT"):   0.78,
    ("BTCUSDT", "BNBUSDT"):   0.75,
    ("BTCUSDT", "XRPUSDT"):   0.65,
    ("BTCUSDT", "DOGEUSDT"):  0.62,
    ("BTCUSDT", "ADAUSDT"):   0.72,
    ("BTCUSDT", "AVAXUSDT"):  0.80,
    ("BTCUSDT", "MATICUSDT"): 0.74,
    ("BTCUSDT", "LINKUSDT"):  0.76,
    ("BTCUSDT", "DOTUSDT"):   0.78,
    ("BTCUSDT", "UNIUSDT"):   0.72,
    ("BTCUSDT", "ATOMUSDT"):  0.74,
    ("BTCUSDT", "NEARUSDT"):  0.76,
    ("BTCUSDT", "FILUSDT"):   0.70,
    # ETH-alt cluster (보통 BTC 보다 더 강한 ρ)
    ("ETHUSDT", "SOLUSDT"):   0.82,
    ("ETHUSDT", "AVAXUSDT"):  0.85,
    ("ETHUSDT", "MATICUSDT"): 0.83,
    ("ETHUSDT", "LINKUSDT"):  0.82,
    ("ETHUSDT", "UNIUSDT"):   0.84,
    ("ETHUSDT", "DOTUSDT"):   0.80,
    ("ETHUSDT", "ATOMUSDT"):  0.78,
    ("ETHUSDT", "NEARUSDT"):  0.80,
    ("ETHUSDT", "ADAUSDT"):   0.74,
    # Alt-alt high (L1 cluster)
    ("SOLUSDT", "AVAXUSDT"):  0.83,
    ("SOLUSDT", "NEARUSDT"):  0.81,
    ("SOLUSDT", "DOTUSDT"):   0.78,
    ("AVAXUSDT", "DOTUSDT"):  0.79,
    ("AVAXUSDT", "NEARUSDT"): 0.80,
    # Meme / payment lower
    ("DOGEUSDT", "XRPUSDT"):  0.55,
}


def _norm(s: str) -> str:
    return (s or "").strip().upper()


def _key(a: str, b: str) -> Tuple[str, str]:
    a, b = _norm(a), _norm(b)
    return (a, b) if a <= b else (b, a)


def is_correlation_guard_enabled() -> bool:
    raw = os.getenv("CRYPTO_CORRELATION_GUARD_ENABLED", "1").strip().lower()
    return raw in ("1", "true", "yes", "on")


def get_block_threshold(default: float = 0.80) -> float:
    raw = os.getenv("CRYPTO_CORRELATION_BLOCK_THRESHOLD")
    if raw is None or raw == "":
        return default
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return default
    if not (0.0 < v <= 1.0):
        return default
    return v


def get_correlation(
    a: str,
    b: str,
    matrix: Optional[Mapping[Tuple[str, str], float]] = None,
) -> Optional[float]:
    """심볼 쌍 ρ. 자기상관은 1.0. 미등록은 None.

    IMP-068 (2026-05-23): ``CRYPTO_CORRELATION_DYNAMIC_ENABLED=1`` (default)
    이고 매 스캔마다 ``rolling_correlation.update_closes()`` 가 candles_1d 를
    push 한 경우 → 동적 30일 Pearson ρ 우선 사용. ``matrix`` override 가
    주어지거나 캐시가 비어/짧으면 정적 매트릭스 fallback.
    """
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return None
    if a == b:
        return 1.0
    # Test override path — always honor explicit matrix arg.
    if matrix is not None:
        return matrix.get(_key(a, b))
    # IMP-068: dynamic rolling ρ first when enabled.
    try:
        from engine.risk.risk import rolling_correlation as _roll
        if _roll.is_dynamic_enabled():
            dyn = _roll.compute_correlation(a, b)
            if dyn is not None:
                return dyn
    except Exception:  # noqa: BLE001
        pass  # fall through to static fallback
    return _DEFAULT_CORRELATION.get(_key(a, b))


def is_correlated_entry_blocked(
    new_symbol: str,
    new_side: str,
    open_positions: Any,
    matrix: Optional[Mapping[Tuple[str, str], float]] = None,
    threshold: Optional[float] = None,
) -> Tuple[bool, str]:
    """동일 방향 고상관 포지션이 존재하면 (True, 사유).

    Args:
        new_symbol: 진입 시도 symbol
        new_side: 'long' / 'short' / OrderSide / PositionSide (문자열화 후 lower)
        open_positions: dict / list / Mapping of Position
        matrix: 테스트용 override
        threshold: 테스트용 override

    Returns:
        (blocked, reason)
    """
    if not is_correlation_guard_enabled():
        return False, "correlation_guard_disabled"

    target = _norm(new_symbol)
    if not target:
        return False, "invalid_symbol"

    side_str = str(new_side).lower()
    # 매핑: 'buy' → long, 'sell' → short, 'orderside.buy' → long
    if "long" in side_str or "buy" in side_str:
        new_dir = "long"
    elif "short" in side_str or "sell" in side_str:
        new_dir = "short"
    else:
        return False, f"unknown_side:{new_side}"

    thr = threshold if threshold is not None else get_block_threshold()

    iterable: Iterable[Any]
    if open_positions is None:
        return False, "no_open_positions"
    if isinstance(open_positions, Mapping):
        iterable = open_positions.values()
    elif isinstance(open_positions, (list, tuple, set)):
        iterable = open_positions
    else:
        try:
            iterable = iter(open_positions)
        except TypeError:
            return False, "invalid_positions_container"

    for pos in iterable:
        sym = getattr(pos, "symbol", None)
        if isinstance(pos, Mapping):
            sym = pos.get("symbol") or sym
        sym = _norm(sym)
        if not sym or sym == target:
            continue
        # 같은 symbol 은 duplicate_position_guard 영역 → skip
        side_attr = getattr(pos, "side", None)
        if isinstance(pos, Mapping):
            side_attr = pos.get("side") or side_attr
        pside = str(side_attr).lower()
        if "long" in pside:
            pdir = "long"
        elif "short" in pside:
            pdir = "short"
        else:
            continue
        if pdir != new_dir:
            continue
        rho = get_correlation(target, sym, matrix=matrix)
        if rho is not None and rho >= thr:
            return True, (
                f"correlated_position(open={sym} {pdir}, "
                f"new={target} {new_dir}, rho={rho:.2f}, thr={thr:.2f})"
            )
    return False, "no_correlated_position"


__all__ = [
    "is_correlation_guard_enabled",
    "get_block_threshold",
    "get_correlation",
    "is_correlated_entry_blocked",
]
