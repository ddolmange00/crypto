"""Recovery-kill trip-side hysteresis: a transient protection_debt must not flap the kill.

LIVE DEFECT (2026-07-21, logs/v3_runtime.log)::

    authority[kill tick]: kill_entries=True  metric_reason='recovery:protective_only' epoch=6
    authority[kill tick]: kill_entries=False metric_reason=''                          epoch=6
    authority[kill tick]: kill_entries=True  metric_reason='recovery:protective_only' epoch=7
    authority[kill tick]: kill_entries=False metric_reason=''                          epoch=7
    ... epoch 8, epoch 9 ...

``recovery:protective_only`` trips ONLY on ``decide_recovery`` PROTECTIVE_ONLY -> ESCALATE, which
(with account/store/owner known) requires ``protection_debt_quantity > 0`` on an open position — an
open position's mark momentarily on the wrong side of its protective stop, or a sub-tick fill->arm
gap. Both self-heal in one to two ticks. The CLEAR path already required three consecutive healthy
samples (``HealthSnapshot.ready``), but the TRIP path fired on a SINGLE bad tick — that asymmetry is
the flap. The fix adds symmetric trip-side hysteresis: a debounce-eligible escalation must persist
``_RECOVERY_ESCALATION_DEBOUNCE_TICKS`` consecutive kill ticks before the durable, epoch-bumping,
alerting kill trips. A genuinely SUSTAINED protection debt still trips (after the debounce); a
fail-closed cause (FAILED / effect-truth loss) is never debounced (covered in test_authority_kill).
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace

from auto_trade.app.ticks import _RECOVERY_ESCALATION_DEBOUNCE_TICKS
from auto_trade.storage.kill import KillFacts
from tests.auto_trade.app.test_kill_boot_window import _armed, _tick


def _reduction(now: datetime, *, debt: float):
    """A reduction with ONE open position and the given protection debt (benign financials).

    Only the fields ``_run_kill_sync`` reads are provided: ``snapshot.positions`` (open-position
    truthiness), ``snapshot.protection_debt_quantity``, ``snapshot.kill_entries``, ``kill_facts``.
    """

    snapshot = SimpleNamespace(
        positions=("XRPUSDT:short",),  # a position stays open across the whole episode
        protection_debt_quantity=debt,
        kill_entries=False,
    )
    facts = KillFacts(
        daily_pnl=0.0,
        equity=10_000.0,
        drawdown_fraction=0.0,
        entry_claims_in_window=0,
        add_claims_in_window=0,
        now=now,
    )
    return SimpleNamespace(snapshot=snapshot, kill_facts=facts)


class _ScriptedReducer:
    """Feeds a scripted protection-debt sequence to consecutive kill ticks."""

    def __init__(self, debts) -> None:
        self._debts = list(debts)
        self.calls = 0

    def current_reduction(self, watermark: datetime, *, mark_hold_max_age_seconds=None):
        debt = self._debts[min(self.calls, len(self._debts) - 1)]
        self.calls += 1
        return _reduction(watermark, debt=debt)


def _run_ticks(assembled, reducer, count: int) -> None:
    assembled.ticks._portfolio_store = reducer
    # Past the cold-registry boot window so the reducer is actually consulted every tick.
    assembled.ticks._boot_scan_complete = True
    for index in range(count):
        asyncio.run(assembled.ticks.kill_tick(_tick(f"kill:{index}")))


def test_transient_protection_debt_never_trips_the_recovery_kill(tmp_path) -> None:
    """THE REGRESSION LOCK. A 1-2 tick debt blip (then covered) must not trip a durable kill.

    Before the fix, tick #1's debt tripped ``recovery:protective_only`` and bumped the epoch.
    """
    assembled = _armed(tmp_path)
    # Debt present for two ticks (< the debounce), then covered again — the self-healing transient.
    reducer = _ScriptedReducer([5.0, 5.0, 0.0, 0.0])
    _run_ticks(assembled, reducer, 4)

    state = assembled.authority_store.read()
    assert state.kill_entries is False
    assert state.kill_reason == ""
    assert state.kill_epoch == 0  # no durable churn — no bogus 대표님 alert, no epoch bump
    assert reducer.calls == 4


def test_sustained_protection_debt_still_trips_after_the_debounce(tmp_path) -> None:
    """A genuinely sustained (every-tick) protection debt still trips — safety preserved."""
    assembled = _armed(tmp_path)
    reducer = _ScriptedReducer([5.0])  # debt on every tick
    assembled.ticks._portfolio_store = reducer
    assembled.ticks._boot_scan_complete = True

    # Ticks before the threshold: debounced, not yet tripped.
    for index in range(_RECOVERY_ESCALATION_DEBOUNCE_TICKS - 1):
        asyncio.run(assembled.ticks.kill_tick(_tick(f"kill:{index}")))
        assert assembled.authority_store.read().kill_entries is False

    # The threshold tick: the sustained escalation is now confirmed -> the durable kill trips.
    asyncio.run(
        assembled.ticks.kill_tick(_tick(f"kill:{_RECOVERY_ESCALATION_DEBOUNCE_TICKS}"))
    )
    state = assembled.authority_store.read()
    assert state.kill_entries is True
    assert state.kill_reason == "recovery:protective_only"
