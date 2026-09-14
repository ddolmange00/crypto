"""EffectStoreReservationReader (I-4a) — active reservations folded for the portfolio reducer."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import pytest

from auto_trade.app.reservation_reader import EffectStoreReservationReader
from auto_trade.storage.effect_store import (
    _RECONSTRUCTED_RESERVATION_LIFETIME,
    SqliteEffectStore,
)
from auto_trade.risk.models import ReservationState, RiskReservation
from tests.auto_trade.execution.test_models_approval import NOW, _order


def _store_with_reserved(tmp_path, *, portfolio_version: int = 7):
    path = tmp_path / "reservations.sqlite3"
    store = SqliteEffectStore(path)
    store.authority_store().initialize(
        kill_epoch=0,
        portfolio_version=portfolio_version,
        bracket_version="bracket-v1",
        health_version="health-v1",
    )
    order, decision = _order()
    store.prepare(order, decision.reservation)
    return path, store, decision.reservation


def test_reader_returns_active_reservation_stamped_with_current_version(tmp_path) -> None:
    _path, store, reservation = _store_with_reserved(tmp_path, portfolio_version=7)
    reader = EffectStoreReservationReader(store)

    result = reader.current(NOW)

    assert len(result) == 1
    read = result[0]
    assert isinstance(read, RiskReservation)
    assert read.reservation_id == reservation.reservation_id
    assert read.state is ReservationState.RESERVED
    assert read.symbol == reservation.symbol
    assert read.risk_cash == pytest.approx(reservation.risk_cash)
    assert read.group_id == reservation.group_id
    # portfolio_version is stamped from the CURRENT authority, not the (unpersisted) original.
    assert read.portfolio_version == 7


def test_reconstructed_created_at_precedes_expiry_by_the_bounded_lifetime(tmp_path) -> None:
    _path, store, reservation = _store_with_reserved(tmp_path)

    read = EffectStoreReservationReader(store).current(NOW)[0]

    assert read.expires_at == reservation.expires_at
    assert read.created_at == reservation.expires_at - _RECONSTRUCTED_RESERVATION_LIFETIME
    assert read.created_at < read.expires_at


def test_released_reservation_is_excluded(tmp_path) -> None:
    path, store, reservation = _store_with_reserved(tmp_path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE risk_reservations SET state = ? WHERE reservation_id = ?",
            (ReservationState.RELEASED.value, reservation.reservation_id),
        )

    assert EffectStoreReservationReader(store).current(NOW) == ()


def test_consumed_reservation_is_excluded(tmp_path) -> None:
    path, store, reservation = _store_with_reserved(tmp_path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE risk_reservations SET state = ? WHERE reservation_id = ?",
            (ReservationState.CONSUMED.value, reservation.reservation_id),
        )

    assert store.read_active_reservations() == ()


def test_reader_requires_timezone_aware_watermark(tmp_path) -> None:
    _path, store, _reservation = _store_with_reserved(tmp_path)
    reader = EffectStoreReservationReader(store)
    with pytest.raises(ValueError, match="timezone-aware"):
        reader.current(datetime(2026, 7, 18, 0, 0, 0))


def test_reader_rejects_non_effect_store() -> None:
    with pytest.raises(TypeError):
        EffectStoreReservationReader(object())


def test_null_expiry_active_reservation_fails_closed(tmp_path) -> None:
    path, store, reservation = _store_with_reserved(tmp_path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE risk_reservations SET expires_at = NULL WHERE reservation_id = ?",
            (reservation.reservation_id,),
        )

    with pytest.raises(ValueError, match="expiry evidence"):
        store.read_active_reservations()
