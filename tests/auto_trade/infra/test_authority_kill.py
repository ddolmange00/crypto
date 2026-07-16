from __future__ import annotations

from auto_trade.infra.kill import AuthorityVersionStore


def _initialized_store(path) -> AuthorityVersionStore:
    store = AuthorityVersionStore(path)
    store.initialize(
        kill_epoch=5,
        portfolio_version=9,
        bracket_version="brackets-v1",
        health_version="health-v2",
    )
    return store


def test_boot_loads_persisted_kill(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    store = _initialized_store(path)
    store.clear()

    tripped = store.trip("manual trip")
    loaded = AuthorityVersionStore(path).read()

    assert tripped.kill_entries
    assert tripped.kill_epoch == 6
    assert loaded == tripped


def test_kill_store_unreadable_fails_closed(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    store = _initialized_store(path)
    store.clear()
    path.unlink()
    path.mkdir()

    state = store.read()

    assert state.kill_entries
    assert state.kill_reason == "authority_store_unreadable"


def test_clear_preserves_epoch_and_published_versions(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    store = _initialized_store(path)
    store.publish_versions(
        portfolio_version=10,
        bracket_version="brackets-v2",
        health_version="health-v3",
    )
    tripped = store.trip("manual trip")

    cleared = store.clear()

    assert not cleared.kill_entries
    assert cleared.kill_epoch == tripped.kill_epoch
    assert cleared.portfolio_version == 10
    assert cleared.bracket_version == "brackets-v2"
    assert cleared.health_version == "health-v3"


def test_clear_cannot_open_an_uninitialized_authority(tmp_path) -> None:
    store = AuthorityVersionStore(tmp_path / "runtime.sqlite3")
    tripped = store.trip("pre-bootstrap trip")

    cleared = store.clear()

    assert tripped.kill_entries
    assert cleared.kill_entries
    assert cleared.kill_epoch == tripped.kill_epoch
