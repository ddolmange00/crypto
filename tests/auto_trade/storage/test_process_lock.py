from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from auto_trade.storage.process_lock import ProcessLease, SingletonAlreadyHeld

_IS_WINDOWS = sys.platform == "win32"


def _read_lock_pid(path: Path) -> str:
    """Read diagnostic PID while a Windows byte-0 pad lock may be held.

    Must not ``read()`` through the locked pad — Windows denies access to the
    locked region even for readers in other handles.
    """
    with path.open("rb") as handle:
        if _IS_WINDOWS:
            handle.seek(1)
        data = handle.read()
    return data.decode("ascii", errors="ignore").strip().splitlines()[0]


def test_process_lease_is_exclusive_and_reacquirable_without_unlink(tmp_path) -> None:
    path = tmp_path / "v3.lock"
    first = ProcessLease.acquire(path)
    marker = _read_lock_pid(path)

    with pytest.raises(SingletonAlreadyHeld):
        ProcessLease.acquire(path)

    first.release()
    assert path.exists()
    assert _read_lock_pid(path) == marker
    second = ProcessLease.acquire(path)
    second.release()


def test_process_lease_file_is_private_and_contains_diagnostic_pid(tmp_path) -> None:
    path = tmp_path / "v3.lock"
    lease = ProcessLease.acquire(path)
    try:
        if not _IS_WINDOWS:
            assert path.stat().st_mode & 0o777 == 0o600
        assert _read_lock_pid(path) == str(os.getpid())
    finally:
        lease.release()


def test_process_lease_rejects_symlink_lock_path(tmp_path) -> None:
    target = tmp_path / "target"
    target.write_text("not a lock", encoding="utf-8")
    link = tmp_path / "v3.lock"
    try:
        link.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"symlink not permitted on this host: {exc}")

    with pytest.raises(OSError):
        ProcessLease.acquire(link)
