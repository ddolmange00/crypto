"""Concurrent status-update test: N threads hammer one STATUS file
with optimistic-seq retries; no update is lost and seq advances by N."""
import sys
import threading
from pathlib import Path

COORD_ROOT = Path(__file__).resolve().parents[1]
if str(COORD_ROOT) not in sys.path:
    sys.path.insert(0, str(COORD_ROOT))

from r0.store import ConcurrentUpdateError  # noqa: E402

from tests.coord_fixture import make_plane  # noqa: E402

N_THREADS = 16


def _bump(plane, wid, tag, errors):
    for _ in range(25):
        try:
            st = plane.store.load_status(wid)
            plane.store.update_status(
                wid, st["seq"],
                lambda d: {**d, "artifacts": d["artifacts"] + [tag],
                           "next_action": tag})
            return
        except ConcurrentUpdateError:
            continue
    errors.append(tag)


def test_concurrent_status_updates_no_loss(tmp_path):
    plane = make_plane(tmp_path)
    start = plane.store.load_status("R1")
    errors: list = []
    threads = [threading.Thread(target=_bump, args=(plane, "R1", f"t{i}", errors))
               for i in range(N_THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    final = plane.store.load_status("R1")
    assert final["seq"] == start["seq"] + N_THREADS
    assert len(final["artifacts"]) == N_THREADS


def test_stale_seq_writer_gets_explicit_conflict(tmp_path):
    plane = make_plane(tmp_path)
    st = plane.store.load_status("R1")
    plane.store.update_status("R1", st["seq"], lambda d: d)
    import pytest
    with pytest.raises(ConcurrentUpdateError):
        plane.store.update_status("R1", st["seq"], lambda d: d)


def test_concurrent_event_appends_keep_seq(tmp_path):
    import threading
    plane = make_plane(tmp_path)
    n = 32

    def _append(i):
        plane.store.append_event({"actor": "R1", "type": "NOTE",
                                  "payload": {"i": i}})

    threads = [threading.Thread(target=_append, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    events = plane.store.read_events(limit=1000)
    seqs = sorted(e["seq"] for e in events)
    assert seqs == list(range(1, len(seqs) + 1))
    assert len(events) == 1 + n  # genesis + n appends
