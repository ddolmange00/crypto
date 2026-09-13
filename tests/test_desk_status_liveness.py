"""A6b: ``/api/status`` answers while a heavy producer holds its single-flight lock.

The orca orchestrator and the ``--ensure`` probe judge the Desk alive by this route. Before this
change every cache key shared one of 64 stripes, so a liveness probe could land behind an unrelated
heavy read model and simply not be answered (astra: ``/api/status`` answered 0 times while a
colliding producer was held; the lead observed ~3 minutes of it after a boot, made worse by the
Desk running at LOW I/O priority since hot-fix 7).

Two properties are locked here: a light key can no longer share a lock with a heavy one, and the
liveness route never queues behind a producer even for its OWN key.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import scripts.ops.crypto_desk as desk
# Imported here on purpose: the status handler does ``from scripts.ops import desk_data``,
# and paying that module's first-import cost inside the TIMED request would measure the
# import, not the lock. The live server has it imported long before any probe arrives.
import scripts.ops.desk_data  # noqa: F401


class _HeldProducer:
    """Holds one cache key's single-flight lock from another thread."""

    def __init__(self, key: str, seconds: float) -> None:
        self._key = key
        self._seconds = seconds
        self._held = threading.Event()
        self._release = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        lock = desk._cache_key_lock(self._key)
        with lock:
            self._held.set()
            self._release.wait(timeout=self._seconds)

    def __enter__(self) -> "_HeldProducer":
        self._thread.start()
        assert self._held.wait(timeout=5.0), "the producer never took its lock"
        return self

    def __exit__(self, *exc) -> None:
        self._release.set()
        self._thread.join(timeout=10.0)


@pytest.fixture(autouse=True)
def _clean_cache():
    with desk._CACHE_LOCK:
        desk._CACHE.clear()
        desk._CACHE_REASONS.clear()
        desk._CACHE_KEY_LOCKS.clear()
    yield
    with desk._CACHE_LOCK:
        desk._CACHE.clear()
        desk._CACHE_REASONS.clear()
        desk._CACHE_KEY_LOCKS.clear()


def test_every_cache_key_has_its_own_single_flight_lock():
    """No striping: a liveness key can no longer collide with a heavy read model's key."""
    keys = ["v3_admin", "funnel", "trade_extras", "market_view", "source-evidence:v1:BTCUSDT"]
    locks = [desk._cache_key_lock(key) for key in keys]
    assert len({id(lock) for lock in locks}) == len(keys)
    assert desk._cache_key_lock("v3_admin") is locks[0], "the same key must reuse its lock"


def test_a_held_heavy_producer_does_not_stall_a_different_key(monkeypatch):
    with _HeldProducer("funnel", 5.0):
        started = time.monotonic()
        value = desk._cached("v3_admin", lambda: {"ok": True}, wait=False)
        assert time.monotonic() - started < 1.0
    assert value == {"ok": True}


def test_a_held_producer_on_the_same_key_still_answers_within_a_second():
    """The liveness contract: never wait, answer from what we have, and say what happened."""
    with desk._CACHE_LOCK:
        desk._CACHE["v3_admin"] = (time.monotonic() - 30.0, {"stale": True})
    with _HeldProducer("v3_admin", 5.0):
        started = time.monotonic()
        value = desk._cached("v3_admin", lambda: {"fresh": True}, wait=False)
        elapsed = time.monotonic() - started
    assert elapsed < 1.0, f"a liveness read waited {elapsed:.2f}s on a producer"
    assert value == {"stale": True}, "it serves the value it has rather than blocking"
    assert "생성 중" in (desk._cache_reason("v3_admin") or ""), "the staleness must be stated"


def test_with_no_previous_value_the_liveness_read_reports_warming_instead_of_waiting():
    with _HeldProducer("v3_admin", 5.0):
        started = time.monotonic()
        value = desk._cached("v3_admin", lambda: {"fresh": True}, wait=False)
        elapsed = time.monotonic() - started
    assert elapsed < 1.0
    assert value is None
    assert "warming" in (desk._cache_reason("v3_admin") or "")


def test_mutation_a_waiting_read_of_the_same_key_does_block():
    """CONTROL: single-flight is still single-flight for the callers that should queue.

    If this stopped blocking, the stampede protection the cache exists for would be gone and the
    test above would be proving nothing.
    """
    with _HeldProducer("v3_admin", 1.0):
        started = time.monotonic()
        desk._cached("v3_admin", lambda: {"fresh": True}, wait=True)
        assert time.monotonic() - started >= 0.5


def test_the_status_route_answers_while_a_producer_is_held(monkeypatch):
    """End to end over HTTP, the way the orchestrator probes it."""

    class _Reader:
        def v3_admin(self):
            time.sleep(30.0)  # a producer that would hang the probe if it were waited on
            return {"kill": {}, "liveness": {}}

    monkeypatch.setattr(desk, "_reader", lambda: _Reader())
    monkeypatch.setattr(desk, "autotrade_enabled", lambda: True, raising=False)

    server = ThreadingHTTPServer(("127.0.0.1", 0), desk.DeskHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with _HeldProducer("v3_admin", 10.0):
            started = time.monotonic()
            with urllib.request.urlopen(base + "/api/status", timeout=5) as response:
                payload = json.loads(response.read())
            elapsed = time.monotonic() - started
    finally:
        server.shutdown()
        server.server_close()

    assert elapsed < 1.0, f"/api/status took {elapsed:.2f}s behind a held producer"
    assert payload["data_ok"] is False
    assert payload["data_reason"], "an unread status must say WHY, not look like a dead bot"
    assert payload["universe"], "the parts that need no producer are still answered"
