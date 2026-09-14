"""S3 (2026-07-22) — pure signal_health calculator per ThesisKind.

Locks the shape the signal-driven exit (S4) depends on: MOMENTUM exits on the first stall,
CONTINUATION tolerates a momentum pullback while structure holds, MEAN_REVERSION banks as price
reverts toward the declared fair value, and every path abstains (None) on a missing driver.
"""

from __future__ import annotations

import pytest

from auto_trade.position.signal_health import signal_health
from auto_trade.setup.models import ExitPolicy, ExitStyle, PriceBand, ThesisKind
from auto_trade.strategies.models import Side


def _policy(kind: ThesisKind, *, ceiling: PriceBand | None = None) -> ExitPolicy:
    return ExitPolicy(
        thesis_kind=kind,
        style=ExitStyle.SWING,
        runner_fraction=0.3,
        structural_ceiling=ceiling,
    )


# ---------------------------------------------------------------- MOMENTUM ----


@pytest.mark.parametrize(
    "momentum, expected",
    [
        (1.0, 1.0),   # strong thesis-aligned momentum → fully alive
        (0.5, 0.5),   # weakening → proportional health
        (0.0, 0.0),   # STALL → dead (첫 정체에 크게 확정)
        (-0.4, 0.0),  # reversed → dead (floored, never negative)
        (-1.0, 0.0),
    ],
)
def test_momentum_health_is_positive_unit_of_momentum(momentum, expected) -> None:
    health = signal_health(
        _policy(ThesisKind.MOMENTUM),
        momentum_value=momentum,
        structure_value=None,  # MOMENTUM ignores structure
        mark_price=100.0,
        entry_price=100.0,
        side=Side.LONG,
    )
    assert health == pytest.approx(expected)


def test_momentum_abstains_on_missing_momentum() -> None:
    assert (
        signal_health(
            _policy(ThesisKind.MOMENTUM),
            momentum_value=None,
            structure_value=0.9,
            mark_price=100.0,
            entry_price=100.0,
            side=Side.LONG,
        )
        is None
    )


# ------------------------------------------------------------ CONTINUATION ----


@pytest.mark.parametrize(
    "structure, momentum, expected",
    [
        # STRUCTURE-PRIMARY (2026-07-23): health = structure_pos·(0.75 + 0.25·trend_ramp(momentum)).
        # Structure is the backbone (broken → 0); momentum only modulates the top quartile.
        (1.0, 1.0, 1.0),        # structure intact + trend aligned → full (1·(0.75+0.25·1))
        (1.0, 0.0, 0.875),      # PULLBACK tolerated: neutral momentum → 1·(0.75+0.25·0.5)
        (1.0, -1.0, 0.75),      # ★핵심 수정: 구조 멀쩡 + momentum 완전 역행 → 0.75(NOT 0). 한 봉의
                                # adverse momentum이 intact structure를 죽이지 않음(되돌림 관용 회복).
        (0.0, 1.0, 0.0),        # structure gone → dead regardless of momentum (구조 이탈)
        (-1.0, 1.0, 0.0),       # structure broken → dead
        (0.5, 0.5, 0.5 * (0.75 + 0.25 * 0.75)),  # partial structure floors, momentum modulates top 25%
    ],
)
def test_continuation_is_structure_primary_momentum_modulates(
    structure, momentum, expected
) -> None:
    health = signal_health(
        _policy(ThesisKind.CONTINUATION),
        momentum_value=momentum,
        structure_value=structure,
        mark_price=100.0,
        entry_price=100.0,
        side=Side.LONG,
    )
    assert health == pytest.approx(expected)


@pytest.mark.parametrize("momentum, structure", [(None, 0.9), (0.9, None), (None, None)])
def test_continuation_abstains_when_either_driver_missing(momentum, structure) -> None:
    assert (
        signal_health(
            _policy(ThesisKind.CONTINUATION),
            momentum_value=momentum,
            structure_value=structure,
            mark_price=100.0,
            entry_price=100.0,
            side=Side.LONG,
        )
        is None
    )


# ---------------------------------------------------------- MEAN_REVERSION ----

# LONG fade: fair value ABOVE entry (bought a dip, expecting a bounce up to the mean).
_LONG_CEILING = PriceBand(low=108.0, high=112.0, reference=110.0)
# SHORT fade: fair value BELOW entry (sold a rip, expecting a drop to the mean).
_SHORT_CEILING = PriceBand(low=88.0, high=92.0, reference=90.0)


@pytest.mark.parametrize(
    "mark, expected",
    [
        (100.0, 1.0),  # at entry → full remaining distance
        (105.0, 0.5),  # halfway to the mean → half remaining
        (110.0, 0.0),  # AT the mean → banked (공정가 도달)
        (115.0, 0.0),  # overshoot → clamped to 0
        (95.0, 1.0),   # underwater → clamped to 1 (inert; exits gate on profit)
    ],
)
def test_mean_reversion_long_distance_to_fair_value(mark, expected) -> None:
    health = signal_health(
        _policy(ThesisKind.MEAN_REVERSION, ceiling=_LONG_CEILING),
        momentum_value=1.0,  # ignored while the distance metric is usable
        structure_value=None,
        mark_price=mark,
        entry_price=100.0,
        side=Side.LONG,
    )
    assert health == pytest.approx(expected)


@pytest.mark.parametrize(
    "mark, expected",
    [
        (100.0, 1.0),
        (95.0, 0.5),
        (90.0, 0.0),
        (85.0, 0.0),
        (105.0, 1.0),
    ],
)
def test_mean_reversion_short_distance_to_fair_value(mark, expected) -> None:
    health = signal_health(
        _policy(ThesisKind.MEAN_REVERSION, ceiling=_SHORT_CEILING),
        momentum_value=1.0,
        structure_value=None,
        mark_price=mark,
        entry_price=100.0,
        side=Side.SHORT,
    )
    assert health == pytest.approx(expected)


def test_mean_reversion_falls_back_to_momentum_without_ceiling() -> None:
    # No fair-value coordinate declared → momentum-reversal proxy.
    assert signal_health(
        _policy(ThesisKind.MEAN_REVERSION, ceiling=None),
        momentum_value=0.7,
        structure_value=None,
        mark_price=100.0,
        entry_price=100.0,
        side=Side.LONG,
    ) == pytest.approx(0.7)


def test_mean_reversion_falls_back_when_ceiling_on_wrong_side() -> None:
    # A LONG fade whose ceiling sits BELOW entry is malformed → refuse to divide, fall back.
    bad = PriceBand(low=88.0, high=92.0, reference=90.0)  # below entry 100 for a LONG
    assert signal_health(
        _policy(ThesisKind.MEAN_REVERSION, ceiling=bad),
        momentum_value=0.4,
        structure_value=None,
        mark_price=100.0,
        entry_price=100.0,
        side=Side.LONG,
    ) == pytest.approx(0.4)


def test_mean_reversion_abstains_without_ceiling_or_momentum() -> None:
    assert (
        signal_health(
            _policy(ThesisKind.MEAN_REVERSION, ceiling=None),
            momentum_value=None,
            structure_value=0.9,
            mark_price=100.0,
            entry_price=100.0,
            side=Side.LONG,
        )
        is None
    )


@pytest.mark.parametrize("mark, entry", [(float("nan"), 100.0), (100.0, float("inf")), (float("inf"), float("nan"))])
def test_mean_reversion_with_declared_ceiling_abstains_on_corrupt_mark(mark, entry) -> None:
    # F1 (quant REFUTE): with a DECLARED, well-formed ceiling, a corrupt mark/entry must ABSTAIN
    # (None) — NOT fall through to the momentum proxy and fabricate an "alive" health (which would
    # spike the S4 decay series into a spurious scale-out). momentum is finite here to prove the
    # abstain wins over the proxy.
    assert (
        signal_health(
            _policy(ThesisKind.MEAN_REVERSION, ceiling=_LONG_CEILING),
            momentum_value=1.0,
            structure_value=None,
            mark_price=mark,
            entry_price=entry,
            side=Side.LONG,
        )
        is None
    )


def test_mean_reversion_without_ceiling_ignores_corrupt_mark_via_proxy() -> None:
    # Complement to F1: when NO ceiling is declared the mark is irrelevant (proxy path), so a corrupt
    # mark does not abstain — momentum still drives. The abstain is scoped to a DECLARED coordinate.
    assert signal_health(
        _policy(ThesisKind.MEAN_REVERSION, ceiling=None),
        momentum_value=0.5,
        structure_value=None,
        mark_price=float("nan"),
        entry_price=float("nan"),
        side=Side.LONG,
    ) == pytest.approx(0.5)


@pytest.mark.parametrize("kind", list(ThesisKind))
def test_every_thesis_kind_yields_a_health_with_valid_drivers(kind) -> None:
    # F3 (quant REFUTE): a fail-closed unrecognized kind returns None (silent no-exit). This locks
    # that EVERY kind currently in the enum produces a health when its drivers are valid — a future
    # 4th kind added without wiring signal_health would fail this test instead of silently no-exiting.
    health = signal_health(
        _policy(kind, ceiling=_LONG_CEILING),
        momentum_value=0.8,
        structure_value=0.8,
        mark_price=104.0,  # finite, inside the entry→ceiling span for the MR distance path
        entry_price=100.0,
        side=Side.LONG,
    )
    assert health is not None
    assert 0.0 <= health <= 1.0


# ------------------------------------------------------------- invariants ----


@pytest.mark.parametrize("kind", list(ThesisKind))
@pytest.mark.parametrize("momentum", [-1.0, -0.3, 0.0, 0.3, 1.0])
@pytest.mark.parametrize("structure", [-1.0, 0.0, 0.5, 1.0])
def test_health_is_always_in_unit_interval_or_none(kind, momentum, structure) -> None:
    health = signal_health(
        _policy(kind, ceiling=_LONG_CEILING),
        momentum_value=momentum,
        structure_value=structure,
        mark_price=104.0,
        entry_price=100.0,
        side=Side.LONG,
    )
    assert health is None or 0.0 <= health <= 1.0


def test_type_guards() -> None:
    with pytest.raises(ValueError):
        signal_health(
            "not-a-policy",  # type: ignore[arg-type]
            momentum_value=1.0,
            structure_value=1.0,
            mark_price=100.0,
            entry_price=100.0,
            side=Side.LONG,
        )
    with pytest.raises(ValueError):
        signal_health(
            _policy(ThesisKind.MOMENTUM),
            momentum_value=1.0,
            structure_value=1.0,
            mark_price=100.0,
            entry_price=100.0,
            side="long",  # type: ignore[arg-type]
        )
