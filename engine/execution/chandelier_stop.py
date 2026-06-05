"""Chandelier Stop — ATR-based trailing stop with ratchet (Chuck Le Beau 1990).

⭐ 2026-05-23 cranky-wilbur Phase A: STOCKBOT 청산 알고리즘 포팅.

학술 backing:
  - Chuck Le Beau (1990) "Trader's Edge" — Chandelier Exit 원본
  - Welles Wilder Jr. (1978) ATR 기반
  - STOCKBOT_V2/engine/chandelier_exit.py 패턴 참조

핵심 원리:
  Long  SL = recent_high − atr × atr_mult  (ratchet UP only)
  Short SL = recent_low  + atr × atr_mult  (ratchet DOWN only)

ratchet (단방향) — 시그널의 핵심: 한 번 올라간 SL은 절대 내려가지 않는다.
이미 확보된 이익을 잠가두고 변동성에 의한 정상적 풀백을 정상 변동으로 인정.

env 게이트:
  CRYPTO_CHANDELIER_ENABLED          (default ON)
  CRYPTO_CHANDELIER_ATR_MULT         (default 3.0)
  CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED  (default OFF) — IMP-121: LLM이 setattr 한
                                       ``position.trail_atr_mult`` 를 우선 사용.
                                       env 기본값(3.0) → LLM 동적 mult 로 override.
"""
from __future__ import annotations

import logging
import os
from typing import Optional

from engine.execution.base import Position, PositionSide

logger = logging.getLogger(__name__)

DEFAULT_ATR_MULT = 3.0


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        v = float(raw)
        if v != v or v <= 0:  # NaN / <=0
            return default
        return v
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def is_enabled() -> bool:
    """Chandelier 트레일링 SL 활성 여부."""
    return _env_bool("CRYPTO_CHANDELIER_ENABLED", True)


def get_atr_mult() -> float:
    """Chandelier ATR 배수 (env 우선)."""
    return _env_float("CRYPTO_CHANDELIER_ATR_MULT", DEFAULT_ATR_MULT)


def dynamic_mult_enabled() -> bool:
    """IMP-121: position.trail_atr_mult (LLM TRAIL action setattr) 우선 사용 여부.

    default OFF — 기존 동작(env 정적 배수) 그대로. 활성화 시 LLM 가 setattr
    한 ``position.trail_atr_mult`` 값을 env 기본값보다 우선 사용한다.
    """
    return _env_bool("CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED", False)


def resolve_position_mult(position: Position, fallback: float) -> float:
    """Position 에 저장된 동적 mult 가 있고 dynamic 모드면 그 값을, 아니면 fallback.

    안전성:
    - dynamic OFF 또는 attr 부재 → fallback
    - attr 값이 비양수/NaN → fallback (조용한 무시, 로그 1회)
    - attr 값이 안전 bound [CRYPTO_TRAIL_MULT_MIN, CRYPTO_TRAIL_MULT_MAX]
      바깥이면 clamp 후 사용 (LLM 오작동 방어)
    """
    if not dynamic_mult_enabled():
        return fallback
    raw = getattr(position, "trail_atr_mult", None)
    if raw is None:
        return fallback
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return fallback
    if v != v or v <= 0:  # NaN / non-positive
        return fallback
    lo = _env_float("CRYPTO_TRAIL_MULT_MIN", 1.0)
    hi = _env_float("CRYPTO_TRAIL_MULT_MAX", 4.0)
    if lo > 0 and hi > lo:
        return max(lo, min(hi, v))
    return v


def compute_chandelier_sl(
    side: str,
    recent_extreme: float,
    atr: float,
    multiplier: float = DEFAULT_ATR_MULT,
) -> Optional[float]:
    """Chandelier SL 산출.

    Args:
        side: "long" 또는 "short"
        recent_extreme: long → 진입 이후 최고가(recent_high)
                        short → 진입 이후 최저가(recent_low)
        atr: ATR 값 (양수)
        multiplier: ATR 배수 (default 3.0)

    Returns:
        long  SL = recent_high - atr * multiplier
        short SL = recent_low  + atr * multiplier
        잘못된 입력 시 None.
    """
    if recent_extreme is None or atr is None:
        return None
    try:
        re = float(recent_extreme)
        a = float(atr)
        m = float(multiplier)
    except (TypeError, ValueError):
        return None
    if re <= 0 or a <= 0 or m <= 0:
        return None
    if a != a or re != re or m != m:  # NaN 가드
        return None
    side_norm = str(side).lower()
    if side_norm == "long":
        return re - a * m
    if side_norm == "short":
        return re + a * m
    return None


def update_recent_extreme(position: Position, mark_price: float) -> None:
    """Position.recent_high / recent_low 갱신 (ratchet 방향만).

    long  → recent_high = max(현재 recent_high or entry_price, mark_price)
    short → recent_low  = min(현재 recent_low  or entry_price, mark_price)
    """
    if mark_price is None or mark_price <= 0:
        return
    is_long = position.side == PositionSide.LONG
    if is_long:
        baseline = position.recent_high if position.recent_high is not None else position.entry_price
        if mark_price > baseline:
            position.recent_high = mark_price
        elif position.recent_high is None:
            position.recent_high = baseline
    else:
        baseline = position.recent_low if position.recent_low is not None else position.entry_price
        if mark_price < baseline:
            position.recent_low = mark_price
        elif position.recent_low is None:
            position.recent_low = baseline


def update_position_sl_ratchet(position: Position, new_sl: float) -> bool:
    """단방향 ratchet — long 은 SL 상향만, short 은 SL 하향만 허용.

    Returns: True if SL was tightened, False otherwise.
    """
    # IMP-SLLOCK: ON 시 SL mutation 을 Position.set_stop_loss 단일 락 경로로 위임
    # (chandelier + pre_tp_profit_trail 가 이 함수에 위임하므로 두 경로 동시 커버).
    # set_stop_loss 의 no-retreat 의미·반환 계약(변경 시 True)은 아래 legacy 와 동일.
    from engine.execution.base import sl_mutation_lock_enabled
    if sl_mutation_lock_enabled() and hasattr(position, "set_stop_loss"):
        return position.set_stop_loss(new_sl)
    if new_sl is None:
        return False
    try:
        ns = float(new_sl)
    except (TypeError, ValueError):
        return False
    if ns != ns or ns <= 0:  # NaN / <=0
        return False
    is_long = position.side == PositionSide.LONG
    current = position.stop_loss
    if current is None:
        position.stop_loss = ns
        return True
    if is_long:
        # long: SL은 entry 미만 → 상향(증가)만 허용
        if ns > current:
            position.stop_loss = ns
            return True
        return False
    else:
        # short: SL은 entry 초과 → 하향(감소)만 허용
        if ns < current:
            position.stop_loss = ns
            return True
        return False


def apply_chandelier_trailing(
    position: Position,
    mark_price: float,
    atr: Optional[float],
    multiplier: Optional[float] = None,
) -> bool:
    """1 cycle 실행 헬퍼: recent_extreme 갱신 + chandelier SL 산출 + ratchet 적용.

    Returns: True if SL was ratcheted this cycle.
    """
    if not is_enabled():
        return False
    if atr is None:
        return False
    try:
        atr_f = float(atr)
    except (TypeError, ValueError):
        return False
    if atr_f <= 0 or atr_f != atr_f:
        return False

    update_recent_extreme(position, mark_price)
    fallback_mult = multiplier if multiplier is not None else get_atr_mult()
    # 진입유형별 trail 배수(추세형 와이드 / 스캘프·역추세 타이트). 프로파일 OFF면 fallback 그대로.
    # multiplier 인자가 명시되면(호출자 강제) 그것 우선 — 프로파일은 env 기본 경로만 대체.
    if multiplier is None:
        try:
            from engine.execution.exit_profile import resolve_chandelier_mult
            fallback_mult = resolve_chandelier_mult(
                getattr(position, "signal_engine", "") or "",
                getattr(position, "trade_style", None),
                fallback_mult,
            )
        except Exception:  # noqa: BLE001 — 프로파일 실패는 env default(보수)
            pass
    # IMP-121: LLM TRAIL action 이 setattr 한 position.trail_atr_mult 우선 사용
    # (default OFF — env 토글 CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED 필요).
    mult = resolve_position_mult(position, fallback_mult)
    side_str = "long" if position.side == PositionSide.LONG else "short"
    extreme = position.recent_high if side_str == "long" else position.recent_low
    if extreme is None:
        return False
    new_sl = compute_chandelier_sl(side_str, extreme, atr_f, mult)
    if new_sl is None:
        return False
    return update_position_sl_ratchet(position, new_sl)
