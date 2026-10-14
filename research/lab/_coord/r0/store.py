"""Atomic durable store for _coord state + append-only event log.

Crash/restart recovery contract:
  * Every JSON document is written to `<name>.tmp` + flush + fsync, then
    atomically moved over the target with os.replace (retried briefly:
    on Windows a concurrent reader can transiently deny the replace).
    A crash can only leave a stale `<name>.tmp`, which load() ignores.
  * The event log is append-only (open/ab → flush → fsync). A torn tail
    line is skipped by replay, never fatal.
  * Concurrent writers use optimistic concurrency: update_status()
    takes expected_seq; on mismatch it raises ConcurrentUpdateError and
    writes nothing, so no update is silently lost.

Stdlib only.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .schema import check_status_doc, utcnow


class CoordError(RuntimeError):
    pass


class NotFoundError(CoordError):
    pass


class ConcurrentUpdateError(CoordError):
    pass


_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(key: str) -> threading.Lock:
    with _LOCKS_GUARD:
        lock = _LOCKS_GUARD and _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


def _replace_with_retry(tmp_name: str, path: Path,
                         attempts: int = 30) -> None:
    """os.replace, retried briefly. On Windows a concurrent reader that
    opened the target without share-delete can transiently refuse the
    replace with PermissionError; spinning a few ms resolves it."""
    for i in range(attempts):
        try:
            os.replace(tmp_name, path)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(0.005)


class CoordStore:
    """Rooted at research/lab/_coord (or any equivalent tree in tests)."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)

    # -- paths ---------------------------------------------------------
    def _doc(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)

    # -- raw JSON ------------------------------------------------------
    def load_json(self, rel: str) -> Any:
        path = self._doc(rel)
        if not path.exists():
            raise NotFoundError(f"coord document not found: {rel}")
        return json.loads(path.read_text(encoding="utf-8"))

    def save_json(self, rel: str, obj: Any) -> None:
        """Atomic write: tmp + fsync + os.replace. Ignores stale .tmp on read."""
        path = self._doc(rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            _replace_with_retry(tmp_name, path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    # -- worker STATUS -------------------------------------------------
    def load_status(self, worker_id: str) -> dict:
        return check_status_doc(
            self.load_json(f"status/{worker_id}.json"))

    def update_status(self, worker_id: str, expected_seq: int | None,
                      mutate: Callable[[dict], dict]) -> dict:
        """Apply mutate(doc) -> doc atomically.

        expected_seq=None skips the concurrency check (R0 bootstrap only).
        On success seq is incremented by exactly 1 and updated_at stamped.
        """
        key = f"status:{self.root}:{worker_id}"
        with _lock_for(key):
            doc = self.load_status(worker_id)
            if expected_seq is not None and doc["seq"] != expected_seq:
                raise ConcurrentUpdateError(
                    f"{worker_id} seq is {doc['seq']}, "
                    f"writer expected {expected_seq} — reload and retry")
            new_doc = mutate(dict(doc))
            new_doc["worker_id"] = worker_id
            new_doc["seq"] = doc["seq"] + 1
            new_doc["updated_at"] = utcnow()
            check_status_doc(new_doc)
            self.save_json(f"status/{worker_id}.json", new_doc)
            return new_doc

    # -- event log -----------------------------------------------------
    def append_event(self, event: dict) -> dict:
        """Append one event with the next seq. Returns the stored event."""
        key = f"events:{self.root}"
        with _lock_for(key):
            log = self._doc("events.jsonl")
            nxt = self._next_event_seq_locked(log) + 1
            stored = {"seq": nxt, "ts": utcnow(), **event}
            line = json.dumps(stored, sort_keys=True, ensure_ascii=False)
            log.parent.mkdir(parents=True, exist_ok=True)
            with open(log, "a+", encoding="utf-8") as fh:
                fh.seek(0, os.SEEK_END)
                if fh.tell() > 0:
                    # Defend the one-JSON-per-line invariant even if a
                    # previous writer left no trailing newline (crash or
                    # hand-written seed): never glue two events together.
                    fh.seek(fh.tell() - 1)
                    if fh.read(1) != "\n":
                        fh.write("\n")
                fh.write(line + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            return stored

    def _next_event_seq_locked(self, log: Path) -> int:
        best = 0
        if log.exists():
            for line in log.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    seq = int(json.loads(line).get("seq", 0))
                except (ValueError, AttributeError):
                    continue  # torn tail line from a crash: skip
                best = max(best, seq)
        return best

    def read_events(self, limit: int = 100) -> list[dict]:
        log = self._doc("events.jsonl")
        if not log.exists():
            return []
        out: list[dict] = []
        for line in log.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                continue  # torn crash tail: skip, never fatal
        return out[-limit:]

    # -- recovery ------------------------------------------------------
    def recover(self) -> dict:
        """Post-crash health check. Returns a report; repairs nothing
        except removing stale *.tmp files left by interrupted writes."""
        removed_tmp: list[str] = []
        for tmp in sorted(self.root.rglob("*.tmp")):
            try:
                tmp.unlink()
                removed_tmp.append(tmp.relative_to(self.root).as_posix())
            except OSError:
                pass
        statuses: dict[str, str] = {}
        status_dir = self.root / "status"
        workers = sorted(p.stem for p in status_dir.glob("*.json")) \
            if status_dir.exists() else []
        for wid in workers:
            try:
                doc = self.load_status(wid)
                statuses[wid] = f"OK seq={doc['seq']} state={doc['state']}"
            except (NotFoundError, ValueError) as exc:
                statuses[wid] = f"BROKEN: {exc}"
        events = self.read_events(limit=10_000)
        seqs = [e.get("seq", 0) for e in events
                if isinstance(e, dict) and isinstance(e.get("seq"), int)]
        contiguous = (not seqs) or (
            sorted(seqs) == list(range(1, max(seqs) + 1)))
        return {
            "removed_tmp": removed_tmp,
            "statuses": statuses,
            "events_replayable": len(events),
            "events_contiguous": contiguous,
        }
