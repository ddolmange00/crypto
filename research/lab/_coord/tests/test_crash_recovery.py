"""Crash/restart recovery test: stale .tmp ignored, torn event tail
skipped, state intact, recover() reports honestly."""
import json
import sys
from pathlib import Path

COORD_ROOT = Path(__file__).resolve().parents[1]
if str(COORD_ROOT) not in sys.path:
    sys.path.insert(0, str(COORD_ROOT))

from tests.coord_fixture import make_plane  # noqa: E402


def test_stale_tmp_never_shadows_real_state(tmp_path):
    plane = make_plane(tmp_path)
    before = plane.store.load_status("R1")
    # Simulate a writer killed mid-replace: stale tmp with garbage.
    stale = plane.store.root / "status" / "R1.json.abc123.tmp"
    stale.write_text("{corrupted", encoding="utf-8")
    after = plane.store.load_status("R1")
    assert after == before
    report = plane.store.recover()
    assert "status/R1.json.abc123.tmp" in report["removed_tmp"]
    assert not list(plane.store.root.rglob("*.tmp"))
    assert plane.store.load_status("R1") == before


def test_torn_event_tail_skipped_on_replay(tmp_path):
    plane = make_plane(tmp_path)
    plane.store.append_event({"actor": "R1", "type": "NOTE",
                              "payload": {"ok": 1}})
    log = plane.store.root / "events.jsonl"
    with open(log, "a", encoding="utf-8") as fh:
        fh.write('{"seq": 999, "torn tail without end')
    events = plane.store.read_events(limit=100)
    assert [e["seq"] for e in events] == [1, 2]
    # A new append after the crash reuses the correct next seq.
    nxt = plane.store.append_event({"actor": "R0", "type": "RECOVERED",
                                    "payload": {}})
    assert nxt["seq"] == 3


def test_append_heals_missing_trailing_newline(tmp_path):
    """A seed file without trailing newline must not glue events."""
    plane = make_plane(tmp_path)
    log = plane.store.root / "events.jsonl"
    raw = log.read_text(encoding="utf-8").rstrip("\n")
    log.write_text(raw, encoding="utf-8")  # simulate hand-written seed
    nxt = plane.store.append_event({"actor": "R0", "type": "NOTE",
                                    "payload": {}})
    assert nxt["seq"] == 2
    assert [e["seq"] for e in plane.store.read_events(limit=10)] == [1, 2]


def test_recover_reports_full_health(tmp_path):
    plane = make_plane(tmp_path)
    report = plane.store.recover()
    assert report["removed_tmp"] == []
    assert all(v.startswith("OK") for v in report["statuses"].values())
    assert report["events_replayable"] == 1
    assert report["events_contiguous"] is True


def test_recover_flags_broken_status(tmp_path):
    plane = make_plane(tmp_path)
    bad = plane.store.root / "status" / "R2.json"
    bad.write_text(json.dumps({"worker_id": "R2", "state": "BOGUS"}),
                   encoding="utf-8")
    report = plane.store.recover()
    assert report["statuses"]["R2"].startswith("BROKEN")
    assert report["statuses"]["R1"].startswith("OK")
