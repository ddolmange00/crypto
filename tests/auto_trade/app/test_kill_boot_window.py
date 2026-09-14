"""Cold-registry boot window: the kill loop must not trip on a restart's empty mark registry.

LIVE DEFECT (2026-07-21, logs/v3_runtime.log around ``runtime phase -> running``)::

    INFO auto_trade.app.boot:runtime phase -> running
    INFO auto_trade.app.ticks:authority[reducer read failed]: kill_entries=True
         metric_reason='reducer:unavailable' manual_reason='' epoch=2
    ValueError: mark snapshot unavailable for BNBUSDT
    INFO auto_trade.app.loops.scan_loop:scan[scan:1]: symbols=6 health=[... BNBUSDT=healthy ...]

``CoherentSnapshotRegistry`` is in-memory, so a restart begins with zero marks, and every
``CadencedLoop`` arms at ``next_deadline = time.monotonic()`` — the kill tick reaches the portfolio
reducer before the scan tick has published anything. With one position open the reducer's ``_mark``
fails closed, and the kill tick converts that into ``reducer:unavailable`` plus a Telegram alert.
It self-healed on the next tick, so the cost was purely a bogus kill + bogus alert per restart.

These tests pin the ordering fix and its four safety invariants: (1) a reducer failure in NORMAL
operation still trips, (2) the auto-release path is untouched, (3) nothing is seeded into the mark
registry (no stale mark can reach a risk judgment), (4) the window is bounded by the first scan
tick's lifetime and cannot become an open-ended kill amnesty.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.app.bootstrap import AssembledRuntime, build_runtime, config_bracket_version
from auto_trade.app.ticks import (
    _MARK_UNAVAILABLE_ESCALATION_SECONDS,
    _MAX_COLD_REGISTRY_SKIPS,
)
from auto_trade.app.types import TickContext
from auto_trade.storage.config import RuntimeConfig, RuntimeMode
from auto_trade.storage.kill import REDUCER_UNAVAILABLE_REASON
from auto_trade.risk.portfolio_reducer import MarkUnavailable
from tests.auto_trade.app.test_bootstrap_runtime import FakeRuntimeTransport
from tests.auto_trade.execution.test_models_approval import NOW
from tests.auto_trade.risk.test_portfolio_reducer import _snapshot


def _config() -> RuntimeConfig:
    return RuntimeConfig(
        mode=RuntimeMode.SHADOW, symbols=("BTCUSDT", "ETHUSDT"), numeric_tuning={}
    )


def _armed(tmp_path) -> AssembledRuntime:
    """An assembled runtime whose authority is published and CLEAR (entries armed)."""
    config = _config()
    assembled = build_runtime(config, base_path=tmp_path, transport=FakeRuntimeTransport())
    assembled.authority_store.publish_versions(
        portfolio_version=0,
        bracket_version=config_bracket_version(config),
        health_version="boot-health-test",
    )
    assembled.authority_store.clear()
    assert assembled.authority_store.read().kill_entries is False
    return assembled


class _MarkDependentReducer:
    """Reproduces the reducer's cold-registry failure without fabricating account rows.

    The raise condition is the PRODUCTION one: ``SqlitePortfolioSnapshotStore._mark`` raises
    ``mark snapshot unavailable for <symbol>`` whenever an open position's symbol is absent from
    the mark reader's ``current(watermark)`` view (portfolio_reducer.py:454-455). This stands in
    for "one position is open", which is the only thing that makes an empty registry fatal.
    """

    def __init__(self, inner, registry, held_symbol: str) -> None:
        self._inner = inner
        self._registry = registry
        self._held_symbol = held_symbol
        self.calls = 0

    def current_reduction(self, watermark: datetime, *, mark_hold_max_age_seconds=None):
        self.calls += 1
        if self._held_symbol not in self._registry.current(watermark):
            # PRODUCTION PARITY: ``SqlitePortfolioSnapshotStore._mark`` raises ``MarkUnavailable``
            # (a ValueError subclass) for this feed-transient case, NOT a plain ValueError. The kill
            # tick distinguishes the two (MarkUnavailable -> HOLD/escalate; other -> immediate trip),
            # so the fake MUST raise the production type or the boot-window tests would silently drift.
            raise MarkUnavailable(f"mark snapshot unavailable for {self._held_symbol}")
        return self._inner.current_reduction(watermark)


class _IntegrityFailingReducer:
    """A GENUINE integrity loss (shadow account/store read failure) — NOT a feed-transient.

    Distinct from ``_MarkDependentReducer``: this stands in for the ``except Exception`` class the
    kill tick must STILL fail closed on with an immediate durable trip (e.g. ``_reduce_account``'s
    ``RuntimeError("shadow account state is unavailable")``). Used to pin that decoupling the mark
    axis did NOT weaken the integrity-loss trip.
    """

    def __init__(self) -> None:
        self.calls = 0

    def current_reduction(self, watermark: datetime, *, mark_hold_max_age_seconds=None):
        self.calls += 1
        raise RuntimeError("shadow account state is unavailable")


def _tick(name: str = "kill:1") -> TickContext:
    return TickContext(tick_id=name, started_monotonic=0.0, deadline_monotonic=60.0)


def _warm(assembled: AssembledRuntime, symbol: str = "BTCUSDT") -> None:
    """Publish one live mark so the registry is no longer cold."""
    assembled.snapshot_registry.publish(_snapshot(symbol, 100.0, datetime.now(timezone.utc)))


# -- the defect ------------------------------------------------------------------------------


def test_kill_tick_does_not_trip_while_the_registry_is_cold_at_boot(tmp_path) -> None:
    """THE REGRESSION LOCK. Before the fix this tick tripped ``reducer:unavailable``."""
    assembled = _armed(tmp_path)
    reducer = _MarkDependentReducer(
        assembled.ticks._portfolio_store, assembled.snapshot_registry, "BTCUSDT"
    )
    assembled.ticks._portfolio_store = reducer

    asyncio.run(assembled.ticks.kill_tick(_tick()))

    state = assembled.authority_store.read()
    assert state.kill_entries is False
    assert state.kill_reason == ""
    # The reducer was not consulted at all — this is an ordering gate, not error tolerance.
    assert reducer.calls == 0


def test_boot_window_skip_notifies_nothing(tmp_path) -> None:
    """대표님 must not receive a kill alert on every restart (the operator-visible symptom)."""
    assembled = _armed(tmp_path)
    assembled.ticks._portfolio_store = _MarkDependentReducer(
        assembled.ticks._portfolio_store, assembled.snapshot_registry, "BTCUSDT"
    )
    observed: list[object] = []

    class _SpyNotifier:
        def observe_kill_state(self, snapshot) -> None:
            observed.append(snapshot)

    assembled.ticks._notifier = _SpyNotifier()

    asyncio.run(assembled.ticks.kill_tick(_tick()))

    assert observed == []


# -- invariant 1: an INTEGRITY loss in NORMAL operation still trips; a FEED gap HOLDs ----------


def test_integrity_failure_after_the_first_scan_still_trips_kill(tmp_path) -> None:
    """A genuine store/account read failure (NOT a feed gap) still fails closed to a durable kill."""
    assembled = _armed(tmp_path)
    reducer = _IntegrityFailingReducer()
    assembled.ticks._portfolio_store = reducer
    # The scan tick has run -> the boot window is over.
    assembled.ticks._boot_scan_complete = True

    with pytest.raises(RuntimeError, match="shadow account state is unavailable"):
        asyncio.run(assembled.ticks.kill_tick(_tick("kill:2")))

    state = assembled.authority_store.read()
    assert state.kill_entries is True
    assert state.kill_reason == REDUCER_UNAVAILABLE_REASON
    assert reducer.calls == 1


def test_mark_unavailable_hold_notifies_nothing(tmp_path) -> None:
    """ALERT HYGIENE (Fix④): a routine mid-session feed gap must not page 대표님 (the operator
    symptom the 90s bound produced — a kill alert on every 순단 tick). The HOLD path observes no
    kill transition, so the notifier is never called."""
    assembled = _armed(tmp_path)
    assembled.ticks._portfolio_store = _MarkDependentReducer(
        assembled.ticks._portfolio_store, assembled.snapshot_registry, "BTCUSDT"
    )
    assembled.ticks._boot_scan_complete = True
    observed: list[object] = []

    class _SpyNotifier:
        def observe_kill_state(self, snapshot) -> None:
            observed.append(snapshot)

    assembled.ticks._notifier = _SpyNotifier()

    asyncio.run(assembled.ticks.kill_tick(_tick("kill:2")))

    assert observed == []  # no kill transition -> no 대표님 page on a routine feed gap


def test_mark_unavailable_after_the_first_scan_holds_not_trips(tmp_path) -> None:
    """CONTRACT CHANGE (network 순단 복원력 Fix①). A mid-session FEED gap (open position with no
    fresh coherent mark — the fapi-순단 case) is a RECOVERABLE observation gap, not an integrity
    loss: below the escalation bound the kill tick HOLDs (no durable trip, no 대표님 alert) instead
    of the old immediate ``reducer:unavailable`` trip. New entries still fail closed independently
    (the entry tick's own ``portfolio_port.current`` raises the same ``MarkUnavailable`` per intent).
    """
    assembled = _armed(tmp_path)
    reducer = _MarkDependentReducer(
        assembled.ticks._portfolio_store, assembled.snapshot_registry, "BTCUSDT"
    )
    assembled.ticks._portfolio_store = reducer
    assembled.ticks._boot_scan_complete = True

    # The tick completes normally (HOLD does not re-raise — no failed-tick noise for a routine gap).
    asyncio.run(assembled.ticks.kill_tick(_tick("kill:2")))

    state = assembled.authority_store.read()
    assert state.kill_entries is False
    assert state.kill_reason == ""
    assert state.kill_epoch == 0  # no durable churn, no epoch bump, no alert
    assert reducer.calls == 1  # the reducer WAS consulted (this is not the boot-window skip)


def _healthy_reduction(watermark: datetime):
    """A minimal SUCCESSFUL reduction (one open position, benign financials) for the success path."""
    from types import SimpleNamespace

    from auto_trade.storage.kill import KillFacts

    snapshot = SimpleNamespace(
        positions=("BTCUSDT:long",),
        protection_debt_quantity=0.0,
        kill_entries=False,
    )
    facts = KillFacts(
        daily_pnl=0.0,
        equity=10_000.0,
        drawdown_fraction=0.0,
        entry_claims_in_window=0,
        add_claims_in_window=0,
        now=watermark,
    )
    return SimpleNamespace(snapshot=snapshot, kill_facts=facts)


def test_mark_unavailable_escalates_when_sustained(tmp_path) -> None:
    """Past the escalation bound a CONTINUOUS feed outage on an open position DOES fail closed to a
    durable kill (an open position blind to equity/drawdown for minutes is a real risk — Fix①/S3)."""
    assembled = _armed(tmp_path)
    reducer = _MarkDependentReducer(
        assembled.ticks._portfolio_store, assembled.snapshot_registry, "BTCUSDT"
    )
    assembled.ticks._portfolio_store = reducer
    assembled.ticks._boot_scan_complete = True

    clock = {"now": datetime.now(timezone.utc)}
    assembled.ticks._clock = lambda: clock["now"]

    # First unavailable tick: below the bound -> HOLD (no trip).
    asyncio.run(assembled.ticks.kill_tick(_tick("kill:1")))
    assert assembled.authority_store.read().kill_entries is False

    # Advance the clock past the escalation bound with the outage still continuous -> escalate.
    clock["now"] = clock["now"] + timedelta(
        seconds=_MARK_UNAVAILABLE_ESCALATION_SECONDS + 1.0
    )
    asyncio.run(assembled.ticks.kill_tick(_tick("kill:2")))

    state = assembled.authority_store.read()
    assert state.kill_entries is True
    assert state.kill_reason == REDUCER_UNAVAILABLE_REASON


def test_feed_recovery_resets_the_escalation_timer(tmp_path) -> None:
    """A successful reduction between gaps resets the outage clock, so escalation only ever measures
    a CONTINUOUS outage — a brief gap long ago cannot 'bank' toward a later, separate gap."""
    assembled = _armed(tmp_path)

    class _AlternatingReducer:
        def __init__(self) -> None:
            self.calls = 0

        def current_reduction(self, watermark: datetime, *, mark_hold_max_age_seconds=None):
            self.calls += 1
            if self.calls == 2:  # the middle tick recovers
                return _healthy_reduction(watermark)
            raise MarkUnavailable("mark snapshot unavailable for BTCUSDT")

    reducer = _AlternatingReducer()
    assembled.ticks._portfolio_store = reducer
    assembled.ticks._boot_scan_complete = True

    clock = {"now": datetime.now(timezone.utc)}
    assembled.ticks._clock = lambda: clock["now"]

    # T0: gap opens -> HOLD (timer starts).
    asyncio.run(assembled.ticks.kill_tick(_tick("kill:1")))
    assert assembled.ticks._mark_unavailable_since is not None

    # T0+901: feed recovers -> success resets the timer to None.
    clock["now"] = clock["now"] + timedelta(
        seconds=_MARK_UNAVAILABLE_ESCALATION_SECONDS + 1.0
    )
    asyncio.run(assembled.ticks.kill_tick(_tick("kill:2")))
    assert assembled.ticks._mark_unavailable_since is None

    # T0+902: a NEW gap opens -> HOLD again, NOT escalation (its own clock just started), even though
    # wall time since the ORIGINAL gap now far exceeds the bound.
    clock["now"] = clock["now"] + timedelta(seconds=1.0)
    asyncio.run(assembled.ticks.kill_tick(_tick("kill:3")))

    assert assembled.authority_store.read().kill_entries is False
    assert reducer.calls == 3


def test_a_published_mark_alone_ends_the_window_even_before_the_first_scan_returns(
    tmp_path,
) -> None:
    """Either latch closes the window: a mark exists, so the reducer is consulted again.

    The window-closing INVARIANT is unchanged (a published mark ends the boot amnesty). The
    CONSEQUENCE changed with Fix①: the consulted reducer raising ``MarkUnavailable`` now HOLDs
    (below the escalation bound) rather than tripping — but it IS consulted (calls == 1), which is
    the property this test pins (the window is over).
    """
    assembled = _armed(tmp_path)
    _warm(assembled, "ETHUSDT")  # some OTHER symbol published; the held one is still unmarkable
    reducer = _MarkDependentReducer(
        assembled.ticks._portfolio_store, assembled.snapshot_registry, "BTCUSDT"
    )
    assembled.ticks._portfolio_store = reducer
    assert assembled.ticks._boot_scan_complete is False

    asyncio.run(assembled.ticks.kill_tick(_tick("kill:2")))

    assert reducer.calls == 1  # the window is over -> the reducer WAS consulted (not skipped)
    state = assembled.authority_store.read()
    assert state.kill_entries is False  # HOLD, not the old immediate trip
    assert state.kill_reason == ""


def test_a_stale_registry_mid_session_is_not_the_boot_window(tmp_path) -> None:
    """Marks published then aged out are NOT graced by the boot-window skip (kill-masking guard).

    The guard this test protects: a mid-session stale mark must not be mistaken for the cold-boot
    window (which would grant an open-ended skip amnesty). It is NOT — the reducer is consulted
    (calls == 1). With Fix① the consulted reducer HOLDs on the feed-transient below the escalation
    bound (entries still fail closed independently) instead of the old durable trip; the escalate
    path past the bound is pinned separately in ``test_mark_unavailable_escalates_when_sustained``.
    """
    assembled = _armed(tmp_path)
    assembled.ticks._boot_scan_complete = True
    # A mark far outside the freshness bound: present in ``latest`` but omitted from ``current``.
    assembled.snapshot_registry.publish(_snapshot("BTCUSDT", 100.0, NOW))
    reducer = _MarkDependentReducer(
        assembled.ticks._portfolio_store, assembled.snapshot_registry, "BTCUSDT"
    )
    assembled.ticks._portfolio_store = reducer

    assert assembled.ticks._in_cold_registry_boot_window() is False
    asyncio.run(assembled.ticks.kill_tick(_tick("kill:3")))

    assert reducer.calls == 1  # consulted, not graced as the boot window
    assert assembled.authority_store.read().kill_entries is False  # HOLD (not trip)


# -- invariant 2: the auto-release path is untouched ------------------------------------------


def test_kill_tick_still_auto_releases_the_reducer_axis_after_the_window(tmp_path) -> None:
    assembled = _armed(tmp_path)
    assembled.authority_store.trip_if_clear(REDUCER_UNAVAILABLE_REASON)
    assert assembled.authority_store.read().kill_entries is True
    assembled.ticks._boot_scan_complete = True

    asyncio.run(assembled.ticks.kill_tick(_tick("kill:4")))

    released = assembled.authority_store.read()
    assert released.kill_entries is False
    assert released.kill_reason == ""


def test_a_kill_latched_before_the_restart_survives_the_boot_window_untouched(tmp_path) -> None:
    """Skipping reads nothing, so it can never release a pre-existing kill either."""
    assembled = _armed(tmp_path)
    assembled.authority_store.trip_if_clear("drawdown:limit")

    asyncio.run(assembled.ticks.kill_tick(_tick()))

    held = assembled.authority_store.read()
    assert held.kill_entries is True
    assert held.kill_reason == "drawdown:limit"


# -- invariant 3: no stale mark can reach a risk judgment -------------------------------------


def test_the_boot_window_seeds_no_mark_into_the_registry(tmp_path) -> None:
    """The fix is an ordering gate; it must not fabricate or reload any mark (no lookahead/stale)."""
    assembled = _armed(tmp_path)
    assembled.ticks._portfolio_store = _MarkDependentReducer(
        assembled.ticks._portfolio_store, assembled.snapshot_registry, "BTCUSDT"
    )

    asyncio.run(assembled.ticks.kill_tick(_tick()))

    assert dict(assembled.snapshot_registry.latest()) == {}
    assert dict(assembled.snapshot_registry.current(datetime.now(timezone.utc))) == {}


# -- invariant 4: the window is bounded -------------------------------------------------------


def test_the_window_closes_when_the_first_scan_tick_succeeds(tmp_path) -> None:
    assembled = _armed(tmp_path)
    assert assembled.ticks._in_cold_registry_boot_window() is True

    asyncio.run(assembled.ticks.scan_tick(_tick("scan:1")))

    assert assembled.ticks._boot_scan_complete is True
    assert assembled.ticks._in_cold_registry_boot_window() is False


def test_the_window_closes_even_when_the_first_scan_tick_raises(tmp_path) -> None:
    assembled = _armed(tmp_path)

    class _RaisingScan:
        async def run_scan(self, tick):
            raise RuntimeError("transport down")

    assembled.ticks._scan_pipeline = _RaisingScan()

    with pytest.raises(RuntimeError, match="transport down"):
        asyncio.run(assembled.ticks.scan_tick(_tick("scan:1")))

    assert assembled.ticks._in_cold_registry_boot_window() is False


def test_the_window_closes_even_when_the_first_scan_tick_times_out(tmp_path) -> None:
    """A hung scan is cancelled by ``CadencedLoop``'s wait_for — the window must still close."""
    assembled = _armed(tmp_path)

    class _HangingScan:
        async def run_scan(self, tick):
            await asyncio.sleep(60)

    assembled.ticks._scan_pipeline = _HangingScan()

    async def run() -> None:
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(assembled.ticks.scan_tick(_tick("scan:1")), timeout=0.05)

    asyncio.run(run())

    assert assembled.ticks._in_cold_registry_boot_window() is False


def test_the_window_is_bounded_by_the_skip_budget_even_if_no_scan_ever_runs(tmp_path) -> None:
    """The hard local bound: a scan worker that never completes a tick buys no open-ended amnesty.

    Without this, both natural closers (first publish / first finished scan tick) are properties of
    the scan loop's liveness, so a scan worker dead before its first completed tick would suppress
    the kill lane forever. The budget makes the bound local and unconditional.
    """
    assembled = _armed(tmp_path)
    reducer = _MarkDependentReducer(
        assembled.ticks._portfolio_store, assembled.snapshot_registry, "BTCUSDT"
    )
    assembled.ticks._portfolio_store = reducer

    async def sequence() -> None:
        # No scan tick ever runs and nothing is ever published.
        for index in range(_MAX_COLD_REGISTRY_SKIPS):
            await assembled.ticks.kill_tick(_tick(f"kill:{index + 1}"))
        assert reducer.calls == 0
        assert assembled.authority_store.read().kill_entries is False
        # Budget exhausted -> the reducer is consulted again (the amnesty is over). The feed-transient
        # then HOLDs below the escalation bound (Fix①) instead of the old immediate trip.
        await assembled.ticks.kill_tick(_tick("kill:budget+1"))

    asyncio.run(sequence())

    assert assembled.ticks._boot_scan_complete is False  # never closed by the scan path
    assert reducer.calls == 1  # the budget bound consulted the reducer (no open-ended amnesty)
    assert assembled.authority_store.read().kill_entries is False  # HOLD, not trip


def test_the_reducer_is_consulted_on_the_very_next_tick_after_the_window_closes(tmp_path) -> None:
    """End-to-end bound: one skipped tick at most, then the reducer is consulted again.

    The window-bounding property (at most one skipped kill tick) is unchanged. With Fix① the
    consulted feed-transient HOLDs below the escalation bound rather than the old immediate trip.
    """
    assembled = _armed(tmp_path)
    reducer = _MarkDependentReducer(
        assembled.ticks._portfolio_store, assembled.snapshot_registry, "BTCUSDT"
    )
    assembled.ticks._portfolio_store = reducer

    async def sequence() -> None:
        await assembled.ticks.kill_tick(_tick("kill:1"))  # cold -> skipped
        await assembled.ticks.scan_tick(_tick("scan:1"))  # window closes here
        await assembled.ticks.kill_tick(_tick("kill:2"))  # consulted -> HOLD

    asyncio.run(sequence())

    assert reducer.calls == 1  # consulted exactly once after the window closed
    assert assembled.authority_store.read().kill_entries is False  # HOLD, not trip
