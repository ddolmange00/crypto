"""CoherentSnapshotRegistry (I-4a) — latest-only publish + watermark-coherent mark reader."""

from __future__ import annotations

from datetime import timedelta

import pytest

from auto_trade.app.snapshot_registry import CoherentSnapshotRegistry
from auto_trade.infra.kill import AuthorityVersionSnapshot, KillPolicyTuning
import auto_trade.risk.portfolio_reducer as reducer_module
from tests.auto_trade.execute.test_models_approval import NOW
from tests.auto_trade.risk.test_portfolio_reducer import (
    EmptyReservationReader,
    SpyAuthorityStore,
    SpyClaimCounter,
    _filled_entry,
    _snapshot,
)


def test_publish_then_latest_returns_the_snapshot() -> None:
    registry = CoherentSnapshotRegistry()
    snapshot = _snapshot("BTCUSDT", 100.0, NOW)

    registry.publish(snapshot)

    latest = registry.latest()
    assert latest["BTCUSDT"] is snapshot


def test_publish_rejects_non_symbol_snapshot() -> None:
    with pytest.raises(TypeError):
        CoherentSnapshotRegistry().publish(object())


def test_latest_only_older_publish_does_not_regress() -> None:
    registry = CoherentSnapshotRegistry()
    newer = _snapshot("BTCUSDT", 200.0, NOW + timedelta(minutes=1))
    older = _snapshot("BTCUSDT", 100.0, NOW)

    registry.publish(newer)
    registry.publish(older)  # earlier captured_at -> must be ignored

    assert registry.latest()["BTCUSDT"] is newer


def test_newer_publish_replaces_older() -> None:
    registry = CoherentSnapshotRegistry()
    older = _snapshot("BTCUSDT", 100.0, NOW)
    newer = _snapshot("BTCUSDT", 200.0, NOW + timedelta(minutes=1))

    registry.publish(older)
    registry.publish(newer)

    assert registry.latest()["BTCUSDT"] is newer


def test_current_returns_only_watermark_coherent_snapshots() -> None:
    registry = CoherentSnapshotRegistry()
    at_watermark = _snapshot("BTCUSDT", 100.0, NOW)
    other_watermark = _snapshot("ETHUSDT", 50.0, NOW + timedelta(minutes=1))
    registry.publish(at_watermark)
    registry.publish(other_watermark)

    coherent = registry.current(NOW)

    assert set(coherent) == {"BTCUSDT"}
    assert coherent["BTCUSDT"] is at_watermark


def test_current_empty_when_no_snapshot_matches_watermark() -> None:
    registry = CoherentSnapshotRegistry()
    registry.publish(_snapshot("BTCUSDT", 100.0, NOW))

    assert registry.current(NOW + timedelta(minutes=5)) == {}


def test_current_requires_timezone_aware_watermark() -> None:
    from datetime import datetime

    registry = CoherentSnapshotRegistry()
    with pytest.raises(ValueError, match="timezone-aware"):
        registry.current(datetime(2026, 7, 18, 0, 0, 0))


def test_registry_is_the_reducer_mark_reader_single_source(tmp_path) -> None:
    # Proves no mark dualization: the reducer marks the open position purely from the shared
    # registry (as MarkSnapshotReader), and the registry's coherent view satisfies the
    # reducer's coherent_watermark==watermark guard.
    path, _store, order, _projection, _lease = _filled_entry(tmp_path)
    watermark = NOW + timedelta(minutes=1)
    mark = order.reference_price * 1.02
    registry = CoherentSnapshotRegistry()
    registry.publish(_snapshot(order.symbol, mark, watermark))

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
