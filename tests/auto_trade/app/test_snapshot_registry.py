"""CoherentSnapshotRegistry (I-4a) — latest-only publish + watermark-coherent mark reader."""

from __future__ import annotations

from datetime import timedelta

import pytest

from auto_trade.app.bootstrap import _mark_freshness_policy
from auto_trade.app.snapshot_registry import CoherentSnapshotRegistry
from auto_trade.storage.kill import AuthorityVersionSnapshot, KillPolicyTuning
import auto_trade.risk.portfolio_reducer as reducer_module
from tests.auto_trade.execution.test_models_approval import NOW
from tests.auto_trade.risk.test_portfolio_reducer import (
    EmptyReservationReader,
    SpyAuthorityStore,
    SpyClaimCounter,
    _filled_entry,
    _snapshot,
)

# The registry's ``current`` frame-age bound = the mark-freshness SSOT (builder MARK requirement,
# _MARK_MAX_AGE_SECONDS = 90s). Tests construct the registry with this same policy so the coherent
# contract they assert is the production one (no dual standard).
_POLICY = _mark_freshness_policy()
_MAX_FRAME_AGE = _POLICY.max_transport_age_seconds


def _registry() -> CoherentSnapshotRegistry:
    return CoherentSnapshotRegistry(_POLICY)


def test_publish_then_latest_returns_the_snapshot() -> None:
    registry = _registry()
    snapshot = _snapshot("BTCUSDT", 100.0, NOW)

    registry.publish(snapshot)

    latest = registry.latest()
    assert latest["BTCUSDT"] is snapshot


def test_publish_rejects_non_symbol_snapshot() -> None:
    with pytest.raises(TypeError):
        _registry().publish(object())


def test_latest_only_older_publish_does_not_regress() -> None:
    registry = _registry()
    newer = _snapshot("BTCUSDT", 200.0, NOW + timedelta(minutes=1))
    older = _snapshot("BTCUSDT", 100.0, NOW)

    registry.publish(newer)
    registry.publish(older)  # earlier captured_at -> must be ignored

    assert registry.latest()["BTCUSDT"] is newer


def test_newer_publish_replaces_older() -> None:
    registry = _registry()
    older = _snapshot("BTCUSDT", 100.0, NOW)
    newer = _snapshot("BTCUSDT", 200.0, NOW + timedelta(minutes=1))

    registry.publish(older)
    registry.publish(newer)

    assert registry.latest()["BTCUSDT"] is newer


def test_current_returns_only_watermark_coherent_snapshots() -> None:
    registry = _registry()
    at_watermark = _snapshot("BTCUSDT", 100.0, NOW)
    other_watermark = _snapshot("ETHUSDT", 50.0, NOW + timedelta(minutes=1))
    registry.publish(at_watermark)
    registry.publish(other_watermark)

    coherent = registry.current(NOW)

    assert set(coherent) == {"BTCUSDT"}
    assert coherent["BTCUSDT"] is at_watermark


def test_current_includes_past_but_fresh_frame() -> None:
    # The #8 fix: a coherent frame captured strictly BEFORE the decision watermark (the normal case —
    # the per-symbol capture clock runs behind wall ``now``) but still within the freshness bound IS
    # returned. The old exact-match contract wrongly omitted it, failing the reducer closed on every
    # open position.
    registry = _registry()
    past = _snapshot("BTCUSDT", 100.0, NOW)
    registry.publish(past)
    fresh_watermark = NOW + timedelta(seconds=_MAX_FRAME_AGE - 1.0)

    coherent = registry.current(fresh_watermark)

    assert set(coherent) == {"BTCUSDT"}
    assert coherent["BTCUSDT"] is past


def test_current_excludes_stale_past_frame() -> None:
    # A coherent past frame OLDER than the freshness bound is omitted, so a held position fails closed
    # at the reducer rather than being marked against a stale frame.
    registry = _registry()
    registry.publish(_snapshot("BTCUSDT", 100.0, NOW))
    stale_watermark = NOW + timedelta(seconds=_MAX_FRAME_AGE + 1.0)

    assert registry.current(stale_watermark) == {}


def test_current_wide_hold_bound_returns_a_frame_older_than_the_entry_freshness() -> None:
    # network 순단 복원력 Fix②: the KILL-path read passes an explicit ``max_age_seconds`` (the
    # open-position mark HOLD bound). A frame OLDER than the default entry-freshness bound but WITHIN
    # the wide hold bound IS returned, so the reducer can mark an open position through a feed gap.
    registry = _registry()
    past = _snapshot("BTCUSDT", 100.0, NOW)
    registry.publish(past)
    beyond_entry_bound = NOW + timedelta(seconds=_MAX_FRAME_AGE + 30.0)

    # Default (entry) read omits it — the 90s freshness / lookahead contract is unchanged.
    assert registry.current(beyond_entry_bound) == {}
    # The wide hold read (kill path) returns it.
    wide = registry.current(beyond_entry_bound, max_age_seconds=_MAX_FRAME_AGE + 60.0)
    assert set(wide) == {"BTCUSDT"}
    assert wide["BTCUSDT"] is past


def test_current_wide_hold_bound_still_omits_a_frame_beyond_it() -> None:
    # The hold bound is a bound, not an amnesty: a frame older than ``max_age_seconds`` is still
    # omitted, so a SUSTAINED outage past the hold bound still fails closed (MarkUnavailable -> the
    # kill tick's escalate path).
    registry = _registry()
    registry.publish(_snapshot("BTCUSDT", 100.0, NOW))
    far_watermark = NOW + timedelta(seconds=500.0)

    assert registry.current(far_watermark, max_age_seconds=300.0) == {}


def test_current_wide_hold_bound_never_relaxes_the_future_guard() -> None:
    # Widening the STALENESS bound must NEVER admit a lookahead frame: a coherent_watermark in the
    # future of the decision watermark is omitted regardless of how wide the hold bound is.
    registry = _registry()
    registry.publish(_snapshot("BTCUSDT", 100.0, NOW + timedelta(seconds=1)))

    assert registry.current(NOW, max_age_seconds=900.0) == {}


def test_current_wide_hold_bound_never_tightens_below_entry_freshness() -> None:
    # A caller asking for tolerance must not accidentally get a STRICTER filter than the default: a
    # ``max_age_seconds`` smaller than the entry policy is floored at the entry bound.
    registry = _registry()
    past = _snapshot("BTCUSDT", 100.0, NOW)
    registry.publish(past)
    within_entry_bound = NOW + timedelta(seconds=_MAX_FRAME_AGE - 1.0)

    # Even with a tiny requested bound, a frame within the entry freshness stays visible.
    wide = registry.current(within_entry_bound, max_age_seconds=1.0)
    assert set(wide) == {"BTCUSDT"}


def test_current_rejects_non_positive_hold_bound() -> None:
    registry = _registry()
    registry.publish(_snapshot("BTCUSDT", 100.0, NOW))
    with pytest.raises(ValueError, match="max_age_seconds must be positive"):
        registry.current(NOW, max_age_seconds=0.0)


def test_current_excludes_future_frame() -> None:
    # A frame whose coherent_watermark is AFTER the decision watermark is a lookahead and is omitted.
    registry = _registry()
    registry.publish(_snapshot("BTCUSDT", 100.0, NOW + timedelta(seconds=1)))

    assert registry.current(NOW) == {}


def test_current_empty_when_no_snapshot_matches_watermark() -> None:
    registry = _registry()
    registry.publish(_snapshot("BTCUSDT", 100.0, NOW))

    # Far in the future of the frame -> beyond the freshness bound -> stale -> omitted.
    assert registry.current(NOW + timedelta(minutes=5)) == {}


def test_current_requires_timezone_aware_watermark() -> None:
    from datetime import datetime

    registry = _registry()
    with pytest.raises(ValueError, match="timezone-aware"):
        registry.current(datetime(2026, 7, 18, 0, 0, 0))


def test_registry_is_the_reducer_mark_reader_single_source(tmp_path) -> None:
    # Proves no mark dualization: the reducer marks the open position purely from the shared
    # registry (as MarkSnapshotReader), and the registry's coherent view (a past-but-fresh frame)
    # satisfies the reducer's future-guard so the open position IS marked.
    path, _store, order, _projection, _lease = _filled_entry(tmp_path)
    frame_at = NOW + timedelta(seconds=1)
    watermark = NOW + timedelta(seconds=2)  # decision clock strictly after the frame (past-but-fresh)
    mark = order.reference_price * 1.02
    registry = _registry()
    registry.publish(_snapshot(order.symbol, mark, frame_at))

    adapter = reducer_module.SqlitePortfolioSnapshotStore(
        path,
        mark_reader=registry,
        reservation_reader=EmptyReservationReader(),
        authority_store=SpyAuthorityStore(
            AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
        ),
        claim_counter=SpyClaimCounter(0),
        allowed_symbols=frozenset({"BTCUSDT"}),
        correlation_clusters={"BTCUSDT": "btc-beta"},
        kill_tuning=KillPolicyTuning(window_minutes=10, count=5),
    )

    snapshot = adapter.current(watermark)

    assert len(snapshot.positions) == 1
    assert snapshot.positions[0].mark_price == pytest.approx(mark)
