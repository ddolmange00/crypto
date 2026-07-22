"""Pure signal-health calculator — how alive is the ENTRY thesis this tick, per ``ThesisKind``.

대표님 2026-07-22: 청산을 미리 정한 가격(TP/RR)이 아니라 **신호 상태**의 함수로 만든다. 이 모듈은
매 tick 측정된 스칼라로부터 신호 강도 ``signal_health ∈ [0, 1]`` 하나를 낸다.

* ``1.0`` — the entry signal is fully intact → hold everything.
* ``0.0`` — the signal is dead → the single manage path scales out.

The EXIT trigger is the *decay* of health while the position is in profit (slice S4), which replaces
the fixed take-profit price. What "signal decay" means differs by setup, so each scenario declares its
:class:`~auto_trade.scenario.models.ThesisKind` and this calculator measures exhaustion the matching
way (design doc §2/§3, ``session_20260722_signal_driven_exit_design.md``):

* ``MOMENTUM``       소진 = 모멘텀 정체. ``health = max(0, momentum)`` — the first STALL
  (momentum → 0) already drives health to 0 so S4 confirms big ("첫 정체에 크게 확정").
* ``CONTINUATION``   소진 = 구조 이탈 / 추세 꺾임, 되돌림은 관용. ``health = structure_floor ×
  trend_ramp`` — structure breaking (``structure ≤ 0``) zeroes health, while a momentum *pullback*
  only softens it (neutral momentum → 0.5 factor, not 0), so a healthy pullback holds a partial.
* ``MEAN_REVERSION`` 소진 = 반전 목적지 도달. ``health = 남은 거리 / 진입→목적지 거리`` toward the
  declared reversion destination (``ExitPolicy.structural_ceiling``): full at entry, 0 at the
  destination, so the runner banks as price reverts. NOTE the destination is weapon-specific — a
  statistical mean/POC for some fades (L2 naked-POC, L4/RF1 envelope mid) but the nearest structural
  target for others (RF3/RF4/RF6/S), NOT always a statistical mean (grok REFUTE: the "공정가" prose was
  imprecise). The distance metric is correct either way — it measures remaining travel to whatever
  coordinate the weapon declared as its fade destination. Absent/malformed ceiling → a momentum-reversal proxy.

Discipline (mirrors :mod:`auto_trade.manage.soft_facts`):

* **Silence on missing input** — when the driving input for the declared kind is ``None``/non-finite,
  this returns ``None`` (abstain). The caller then holds; a missing signal never fabricates an exit
  (결측 = 발화 없음).
* **Pure** — no I/O, no env, no order submission, no clock. It reads already-computed tick scalars
  and the birth ``ExitPolicy`` only. It measures signal strength; it does NOT decide the scale-out
  fraction (S4's ``health-drop × profit × style``) and never overrides the hard safety lines
  (invalidation / kill / liquidation buffer), which stay above it (§5 경계).

The unit→health maps ((x+1)/2 and ``max(0, x)``) are structural normalizations of the already
side-normalized [-1, +1] group evidence, not tuned magnitudes — there is nothing to calibrate here.
"""

from __future__ import annotations

import math
from typing import Optional

from auto_trade.scenario.models import ExitPolicy, PriceBand, ThesisKind
from auto_trade.strategy.models import Side


def _finite(value: Optional[float]) -> Optional[float]:
    """Return the float when finite (and not a bool), else ``None`` (missing/corrupt = abstain)."""
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return f if math.isfinite(f) else None


def _clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else 1.0 if x > 1.0 else x


def _positive_unit(x: float) -> float:
    """[-1, +1] → [0, 1] with a hard floor at 0: a neutral-or-adverse read (``x ≤ 0``) is dead.

    Used where "stall = exhaustion": MOMENTUM decay and the CONTINUATION structure factor. Momentum
    or structure reaching 0 (stall / structure breaking) yields health 0, not 0.5 — this is what makes
    MOMENTUM confirm big on the first stall and CONTINUATION exit on structure loss.
    """
    return _clamp01(x)


def _trend_ramp(x: float) -> float:
    """[-1, +1] → [0, 1] linear (neutral 0 → 0.5): a pullback-TOLERANT map.

    Used for the CONTINUATION trend factor only. A momentum pullback to neutral softens health to a
    0.5 factor rather than zeroing it, so a "눌림 not 붕괴" pullback (structure still intact) holds a
    partial instead of flushing — the tolerance CONTINUATION is defined to have.
    """
    return _clamp01((x + 1.0) / 2.0)


def _reversion_distance_health(
    ceiling: Optional[PriceBand], mark: float, entry: float, side: Side
) -> Optional[float]:
    """Fraction of the entry→fair-value path NOT yet travelled, or ``None`` when it is ill-defined.

    For a LONG fade the fair value sits ABOVE entry, for a SHORT fade BELOW; ``span`` is that signed
    distance oriented to the profit direction. ``None`` (caller falls back) when no ceiling is
    declared or the ceiling is on the wrong side of entry (``span ≤ 0`` — a malformed target we refuse
    to divide by). Clamped to [0, 1]: at entry → 1, at the mean → 0, overshoot → 0, underwater
    (travelled < 0) → 1 (health only gates exits while in profit, so an underwater 1 is inert).
    """
    if ceiling is None:
        return None
    fair = ceiling.reference
    span = (fair - entry) if side is Side.LONG else (entry - fair)
    if not math.isfinite(span) or span <= 0:
        return None
    travelled = (mark - entry) if side is Side.LONG else (entry - mark)
    remaining = (span - travelled) / span
    if not math.isfinite(remaining):
        return None
    return _clamp01(remaining)


def signal_health(
    policy: ExitPolicy,
    *,
    momentum_value: Optional[float],
    structure_value: Optional[float],
    mark_price: float,
    entry_price: float,
    side: Side,
) -> Optional[float]:
    """Signal strength ``∈ [0, 1]`` for the declared ``ThesisKind``, or ``None`` (abstain).

    ``momentum_value``/``structure_value`` are the side-normalized [-1, +1] soft group evidence
    (``_group_value(evidence, MOMENTUM/STRUCTURE)`` — +1 supports holding). ``mark_price`` /
    ``entry_price`` / ``side`` + ``policy.structural_ceiling`` supply the MEAN_REVERSION geometry.
    """
    if not isinstance(policy, ExitPolicy):
        raise ValueError("policy must be an ExitPolicy")
    if not isinstance(side, Side):
        raise ValueError("side must be a Side")

    kind = policy.thesis_kind
    momentum = _finite(momentum_value)
    structure = _finite(structure_value)

    if kind is ThesisKind.MOMENTUM:
        # 소진 = 모멘텀 정체. First stall (momentum → 0) → health 0 → S4 confirms big.
        if momentum is None:
            return None
        return _positive_unit(momentum)

    if kind is ThesisKind.CONTINUATION:
        # STRUCTURE-PRIMARY (2026-07-23 "먹을 때 크게" 수술 — audit+codex): structure is the trend's
        # backbone; momentum only MODULATES the top quartile. The prior ``structure × trend_ramp(momentum)``
        # multiplicative form let a SINGLE adverse-momentum bar (trend_ramp→0) zero the health even with
        # structure fully intact, banking 65% of a healthy pullback (defeating 되돌림 관용). Now a broken
        # structure (``structure ≤ 0``) still zeroes health, but an intact structure floors health at 0.75
        # of its structure strength and momentum only scales the remaining 0.25. Both inputs required —
        # a missing driver abstains (결측 = 발화 없음).
        if momentum is None or structure is None:
            return None
        structure_pos = _positive_unit(structure)
        if structure_pos <= 0.0:
            return 0.0
        return _clamp01(structure_pos * (0.75 + 0.25 * _trend_ramp(momentum)))

    if kind is ThesisKind.MEAN_REVERSION:
        # 반전 목적지까지 남은 거리 (가까울수록 낮음). Destination = the declared structural ceiling
        # (a POC/mean for some fades, a structural target for others — weapon-specific, not always a mean).
        ceiling = policy.structural_ceiling
        if ceiling is not None:
            # A DECLARED fair-value coordinate is the primary driver. If the mark/entry needed to
            # measure distance to it is corrupt (non-finite), ABSTAIN — never fall through to the
            # momentum proxy, which would fabricate an "alive" health and spike the S4 decay series
            # (결측 = 발화 없음, the same discipline momentum/structure already get above). F1 fix:
            # mark/entry get the same _finite gate the group evidence does.
            mark = _finite(mark_price)
            entry = _finite(entry_price)
            if mark is None or entry is None:
                return None
            distance = _reversion_distance_health(ceiling, mark, entry, side)
            if distance is not None:
                return distance
            # ceiling present but on the WRONG side of entry (span<=0, malformed target): fall through
            # to the momentum proxy below (a genuine no-usable-coordinate case).
        # No fair-value coordinate declared (or a malformed wrong-side one) → momentum-reversal proxy:
        # reversion momentum still in our favor = signal alive, momentum flipped = dead. Abstains if
        # momentum is also missing.
        if momentum is None:
            return None
        return _positive_unit(momentum)

    # Defensive: an unrecognized kind never fabricates a health (the enum is closed today).
    return None


__all__ = ["signal_health"]
