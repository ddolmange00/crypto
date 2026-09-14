from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.storage.ownership import OwnershipConflict, SqliteOwnershipStore


NOW = datetime(2026, 7, 16, 12, 0, tzinfo=timezone.utc)


def test_owner_lease_fences_expired_process_and_token_is_monotonic(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    store = SqliteOwnershipStore(path)
    first = store.acquire("effect-outbox", "process-a", NOW, timedelta(seconds=10))

    with pytest.raises(OwnershipConflict, match="currently owned"):
        store.acquire(
            "effect-outbox",
            "process-b",
            NOW + timedelta(seconds=1),
            timedelta(seconds=10),
        )

    second = SqliteOwnershipStore(path).acquire(
        "effect-outbox",
        "process-b",
        NOW + timedelta(seconds=11),
        timedelta(seconds=10),
    )

    assert first.fencing_token == 1
    assert second.fencing_token == 2
    with pytest.raises(OwnershipConflict, match="stale fencing token"):
        store.assert_fence(first, NOW + timedelta(seconds=11))
    SqliteOwnershipStore(path).assert_fence(second, NOW + timedelta(seconds=12))


def test_same_owner_renewal_fences_every_pre_renewal_lease(tmp_path) -> None:
    store = SqliteOwnershipStore(tmp_path / "runtime.sqlite3")
    first = store.acquire("position:1", "manager-a", NOW, timedelta(seconds=5))
    renewed = store.acquire(
        "position:1",
        "manager-a",
        NOW + timedelta(seconds=2),
        timedelta(seconds=10),
    )

    assert renewed.fencing_token > first.fencing_token
    assert renewed.expires_at == NOW + timedelta(seconds=12)
    with pytest.raises(OwnershipConflict, match="stale fencing token"):
        store.assert_fence(first, NOW + timedelta(seconds=3))


def test_release_is_fenced_and_does_not_delete_new_owner(tmp_path) -> None:
    store = SqliteOwnershipStore(tmp_path / "runtime.sqlite3")
    old = store.acquire("position:1", "manager-a", NOW, timedelta(seconds=1))
    new = store.acquire(
        "position:1",
        "manager-b",
        NOW + timedelta(seconds=2),
        timedelta(seconds=10),
    )

    with pytest.raises(OwnershipConflict, match="stale fencing token"):
        store.release(old)
    store.assert_fence(new, NOW + timedelta(seconds=3))


def test_release_then_reacquire_never_reuses_a_fencing_token(tmp_path) -> None:
    store = SqliteOwnershipStore(tmp_path / "runtime.sqlite3")
    first = store.acquire("effect-outbox", "executor-a", NOW, timedelta(seconds=10))
    store.release(first)
    second = store.acquire(
        "effect-outbox", "executor-a", NOW + timedelta(seconds=1), timedelta(seconds=10)
    )
    assert second.fencing_token > first.fencing_token
    with pytest.raises(OwnershipConflict, match="stale fencing token"):
        store.assert_fence(first, NOW + timedelta(seconds=2))
