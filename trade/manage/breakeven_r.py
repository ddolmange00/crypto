"""IMP-061 — R-based BreakEven SL trigger.

Independent of TP1 partial-exit logic. When unrealized profit reaches
``CRYPTO_BREAKEVEN_R_MULTIPLE`` × initial-risk (R) the SL is moved to
``entry_price`` (or, when IMP-BE-AWARE is enabled, to a fee/slippage-aware
secured-profit offset above/below entry) to defend the position against a
reversal back to loss.

Trigger formula (per side):
    LONG : R = (mark - entry) / (entry - initial_stop_loss)
    SHORT: R = (entry - mark) / (initial_stop_loss - entry)

Requires:
    position.initial_stop_loss  — set automatically by Position.__post_init__
    position.be_moved_by_r      — idempotency flag (no re-fire)

Enabled by default as part of the paper trading system. Explicit env OFF is
rollback/diagnostic only.

IMP-BE-AWARE (2026-05-26) — Fee/slippage-aware secured breakeven (default ON):
    When ``CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED=1`` the SL moves to
    ``entry ± max(fee_offset, r_offset)`` instead of exact ``entry``, where:
        fee_offset = (2·fee_rate + 2·slippage_pct) · entry · fee_mult
        r_offset   = CRYPTO_BREAKEVEN_BUFFER_R · initial_risk_dist
    This prevents the classic "한 틱 본절로스" pattern where a single-tick
    wick back to entry triggers SL but round-trip fee already turned the
    "breakeven" into a small loss. Reference: Van K. Tharp ``secure
    breakeven`` and Larry Williams ``lock-in`` standards.
"""
from __future__ import annotations

import os
from typing import Optional

from trade.execute.base import Position, PositionSide, sl_mutation_lock_enabled


# IMP-BE-AWARE defaults — kept in sync with config/settings.Settings defaults.
_DEFAULT_FEE_RATE = 0.0004
_DEFAULT_SLIPPAGE_BPS = 1.0
_DEFAULT_BUFFER_R = 0.2
_DEFAULT_FEE_BUFFER_MULT = 1.0


def _env_float_safe(name: str, default: float) -> float:
    """Read env float with safe fallback. Empty/invalid value → default."""
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def be_buffer_r() -> float:
    """BE 이동 buffer(R 단위) 공개 접근자 — `CRYPTO_BREAKEVEN_BUFFER_R`(기본 0.2) SSOT.

    2026-07-08 quant REFUTE F2 소비처: TIME_STOP 이익-러너 부분전환 게이트가 이 값 미만
    fav_r 에서 발동하면 BE SL 이 현재가를 넘어 다음 틱 즉시 스톱아웃(라벨만 SL 로 오염) →
    monitor 게이트가 이 buffer 를 하한으로 재사용한다(별도 상수 신설 금지 — 소스 단일화).
    """
    return max(0.0, _env_float_safe("CRYPTO_BREAKEVEN_BUFFER_R", _DEFAULT_BUFFER_R))


def is_enabled() -> bool:
    return os.getenv("CRYPTO_BREAKEVEN_R_ENABLED", "1").strip() not in (
        "0", "false", "False", "no", "off", "",
    )


def trigger_multiple() -> float:
    """+R multiple required to trigger BE move (default 1.0R)."""
    try:
        value = float(os.getenv("CRYPTO_BREAKEVEN_R_MULTIPLE", "1.0"))
    except (TypeError, ValueError):
        return 1.0
    return value if value > 0 else 1.0


# ── IMP-BE-AWARE — fee/slippage-aware secured breakeven (default ON) ─────

def fee_aware_enabled() -> bool:
    """Return True when fee/slippage-aware BE offset is enabled (default ON).

    Toggle: ``CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED``.
    """
    return os.getenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1").strip() not in (
        "0", "false", "False", "no", "off", "",
    )


def compute_be_offset_raw(
    entry_price: Optional[float],
    initial_stop_loss: Optional[float],
    *,
    fee_rate: Optional[float] = None,
    slippage_bps: Optional[float] = None,
) -> float:
    """Generic IMP-BE-AWARE offset (Position-independent).

    Same maths as :func:`compute_be_offset` but takes raw scalars so the
    backtest simulator (which uses its own ``_OpenPosition`` dataclass) can
    share the runtime formula without coupling. ``fee_rate`` / ``slippage_bps``
    fall back to env (``FEE_RATE`` / ``SLIPPAGE_BPS``) and finally to module
    defaults if neither is supplied.

    Returns ``0.0`` when fee-aware mode is disabled, when entry/initial SL
    are missing or invalid, or when the computed offset would be non-positive.
    """
    if not fee_aware_enabled():
        return 0.0
    if entry_price is None or initial_stop_loss is None:
        return 0.0
    try:
        ep = float(entry_price)
        sl = float(initial_stop_loss)
    except (TypeError, ValueError):
        return 0.0
    if ep <= 0:
        return 0.0

    if fee_rate is None:
        fee_rate = _env_float_safe("FEE_RATE", _DEFAULT_FEE_RATE)
    if slippage_bps is None:
        slippage_bps = _env_float_safe("SLIPPAGE_BPS", _DEFAULT_SLIPPAGE_BPS)
    fee_rate = max(0.0, float(fee_rate))
    slippage_bps = max(0.0, float(slippage_bps))
    fee_mult = max(0.0, _env_float_safe("CRYPTO_BREAKEVEN_FEE_BUFFER_MULT", _DEFAULT_FEE_BUFFER_MULT))
    buffer_r = be_buffer_r()  # 공개 접근자 재사용(값 보존 — 소스 단일화 2026-07-08)

    # IMP-321(#5): 왕복비용 공식 cost_model SSOT 위임(값 보존 — 2·fee + 2·slip).
    from trade.execute.cost_model import round_trip_cost_pct
    fee_pct = round_trip_cost_pct(fee_rate=fee_rate, slippage_pct=slippage_bps / 10_000.0)
    fee_offset = fee_pct * ep * fee_mult

    initial_risk_dist = abs(ep - sl)
    r_offset = initial_risk_dist * buffer_r

    offset = max(fee_offset, r_offset)
    return offset if offset > 0 else 0.0


def compute_be_offset(position: Position) -> float:
    """Return additive offset for breakeven SL in price units (always ≥ 0).

    Combines:
        fee_offset = (2·fee_rate + 2·slippage_pct) · entry · fee_mult
                     — covers round-trip taker fee + slippage
        r_offset   = CRYPTO_BREAKEVEN_BUFFER_R · initial_risk_dist
                     — secures a fraction of 1R as locked-in profit

    Final offset = max(fee_offset, r_offset) so both protections coexist.

    Returns ``0.0`` when the fee-aware mode is disabled, when entry/initial
    SL are missing, or when the computed offset would be non-positive.
    Callers can therefore add the result unconditionally — a zero offset
    preserves the legacy exact-entry BE behaviour.
    """
    return compute_be_offset_raw(
        position.entry_price,
        position.initial_stop_loss,
    )


def be_offset_r(position: Position) -> float:
    """BE offset 을 **R 단위**로 환산(= compute_be_offset / initial_risk_dist). 항상 ≥ 0.

    2026-07-08 quant REFUTE S2-1 소비처: TIME_STOP 이익-러너 부분전환 게이트(F2)가 잔량을
    "즉시 스톱아웃되지 않을" 만큼만 통과시키려면, fav_r 이 **BE SL 이 현재가에 도달하는 최소 R**
    를 넘어야 한다. 그 최소 R = BE offset(가격) / risk_dist = max(fee_offset, r_offset)/risk_dist
    = max(fee_offset_R, buffer_r). be_buffer_r()(=r_offset 성분만)로는 **타이트 스톱(fee_offset
    지배, 스톱거리<~0.5%)** 구간을 못 커버해 잔량이 즉시 SL 로 청산·오라벨된다(F2 가 없애려던 결함).
    initial_risk_dist≤0(미상 SL)면 0.0(보수 — 게이트 무력화 아님, 호출부가 fallback).
    """
    try:
        entry = float(position.entry_price or 0.0)
        isl = float(position.initial_stop_loss or 0.0)
    except (TypeError, ValueError):
        return 0.0
    risk_dist = abs(entry - isl)
    if risk_dist <= 0:
        return 0.0
    return compute_be_offset(position) / risk_dist


def compute_breakeven_stop(position: Position) -> Optional[float]:
    """Return the side-aware breakeven stop candidate.

    Legacy mode returns exact entry. Fee-aware mode returns entry plus/minus the
    computed secured offset. The candidate is not applied directly because
    callers still need to ratchet against the current SL to prevent retreat.
    """
    if position.entry_price is None or position.entry_price <= 0:
        return None
    offset = compute_be_offset(position)
    entry = float(position.entry_price)
    if position.side == PositionSide.LONG:
        return entry + offset
    return entry - offset


def ratchet_breakeven_stop(position: Position) -> Optional[float]:
    """Return a no-retreat breakeven stop for TP1/BE-R paths.

    LONG stops can only move upward; SHORT stops can only move downward. This
    lets TP1 share the fee-aware BE target without downgrading an already better
    BE-R or Chandelier stop.
    """
    candidate = compute_breakeven_stop(position)
    if candidate is None:
        return None
    current = position.stop_loss
    if current is None:
        return candidate
    try:
        current_f = float(current)
    except (TypeError, ValueError):
        return candidate
    if current_f <= 0 or current_f != current_f:
        return candidate
    if position.side == PositionSide.LONG:
        return max(current_f, candidate)
    return min(current_f, candidate)


def compute_r_multiple(position: Position, mark: float) -> Optional[float]:
    """Return the current unrealized profit in R-multiples, or None when
    R cannot be computed (missing initial SL, zero risk distance, etc.).

    IMP-297: 이것은 **execution_r**(avg_entry=entry_price + initial_sl 기준) — BE 트리거의
    '현재 평균단가 기준 포지션이 얼마나 갔나'. 단일 출처 `r_multiples.execution_r` 로 위임
    (기존 공식과 동일 — 행동 무변경, R 좌표계 통합). 학습용 strategy_r 은 별도.
    """
    from trade.execute.r_multiples import execution_r
    return execution_r(position, mark)


def should_move_to_breakeven(
    position: Position,
    mark: float,
    *,
    conviction: Optional[float] = None,
) -> bool:
    """Pure predicate — no state mutation.

    B-BE (2026-07-14): optional ``conviction`` — 추세 살아있으면(delta≥θ) 정적 R 트리거 +
    ``extra_r`` 를 더 요구해 premature BE 이동을 늦춘다(winner-timing BE-defer, replay +0.096R).
    conviction None = 기존 정적 경로 byte-identical. SL 후퇴 없음(보호 이동만).
    """
    if not is_enabled():
        return False
    target = compute_breakeven_stop(position)
    if target is None and position.entry_price is not None:
        target = float(position.entry_price)
    if position.be_moved_by_r:
        if not fee_aware_enabled() or position.stop_loss is None or target is None:
            return False
        if position.side == PositionSide.LONG and position.stop_loss >= target:
            return False
        if position.side == PositionSide.SHORT and position.stop_loss <= target:
            return False
    if position.entry_price is None or position.entry_price <= 0:
        return False
    # If SL already at-or-better than the side-aware BE target, BE-R has
    # nothing to add. In fee-aware mode this still allows old exact-entry BE
    # stops to upgrade to entry±offset once the R trigger is reached.
    if position.stop_loss is not None:
        if position.side == PositionSide.LONG and position.stop_loss >= target:
            return False
        if position.side == PositionSide.SHORT and position.stop_loss <= target:
            return False

    r = compute_r_multiple(position, mark)
    if r is None:
        return False
    # 진입유형별 BE 트리거(추세형 늦은 BE=1.0R / 스캘프·역추세 빠른 BE=0.4R). 프로파일 OFF → 기존 env.
    _trigger = trigger_multiple()
    try:
        from trade.execute.exit_profile import resolve_be_trigger_r
        _profiled = resolve_be_trigger_r(
            getattr(position, "signal_engine", "") or "",
            getattr(position, "trade_style", None), _trigger)
        if _profiled is not None:
            _trigger = _profiled
    except Exception:  # noqa: BLE001 — 프로파일 실패는 env default(보수)
        pass
    # OWNER: scale_in 시나리오(2차 평단 개선 완료) → 더 이른 이익 잠금 (≤0.55R)
    # 100년차: 평단 깎아 넣은 뒤 BE 를 늦추면 되돌림에 다시 먹힘
    try:
        _lp = str(getattr(position, "leg_policy", "") or "").strip().lower().replace("-", "_")
        _sid = str(getattr(position, "scenario_id", "") or "").strip()
        if _sid and _lp in ("scale_in", "ladder", "two_leg", "2leg", ""):
            _trigger = min(float(_trigger), 0.55)
    except Exception:  # noqa: BLE001
        pass
    # B-BE: conviction alive → 추가 R 요구(defer premature BE)
    if conviction is not None:
        try:
            import math
            if math.isfinite(float(conviction)):
                from trade.manage.manage_conviction import (
                    manage_be_defer_extra_r,
                    manage_be_defer_theta,
                )
                if float(conviction) >= manage_be_defer_theta():
                    _trigger = float(_trigger) + manage_be_defer_extra_r()
        except Exception:  # noqa: BLE001 — conviction 경로 실패=정적 트리거
            pass
    return r >= _trigger


def apply_breakeven_r(
    position: Position,
    mark: float,
    *,
    conviction: Optional[float] = None,
) -> bool:
    """If trigger conditions hold, move SL to entry (± fee-aware offset).

    Legacy behaviour (IMP-061 default OFF mode): SL moves to exact
    ``position.entry_price`` — vulnerable to single-tick wicks + round-trip
    fee turning "breakeven" into a small loss.

    IMP-BE-AWARE behaviour (when ``CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED=1``):
    SL moves to ``entry + offset`` (LONG) or ``entry − offset`` (SHORT)
    where ``offset = compute_be_offset(position)`` covers round-trip fee +
    fraction of initial risk.

    B-BE: optional ``conviction`` forwarded to :func:`should_move_to_breakeven`.

    Returns True when SL was moved, False otherwise.
    """
    if not should_move_to_breakeven(position, mark, conviction=conviction):
        return False
    new_sl = ratchet_breakeven_stop(position)
    if new_sl is None:
        return False
    # IMP-SLLOCK: ratchet_breakeven_stop 의 max/min 은 stale read 기준 → 락 하 재검(set_stop_loss).
    # stub(test) → legacy 직접 write. OFF → legacy.
    if sl_mutation_lock_enabled() and hasattr(position, "set_stop_loss"):
        position.set_stop_loss(new_sl)
    else:
        position.stop_loss = new_sl
    position.be_moved_by_r = True
    return True


__all__ = (
    "is_enabled",
    "trigger_multiple",
    "compute_r_multiple",
    "should_move_to_breakeven",
    "apply_breakeven_r",
    "fee_aware_enabled",
    "compute_be_offset",
    "compute_be_offset_raw",
    "compute_breakeven_stop",
    "ratchet_breakeven_stop",
)
