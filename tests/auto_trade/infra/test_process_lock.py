from __future__ import annotations

import os
from pathlib import Path

import pytest

from auto_trade.infra.process_lock import ProcessLease, SingletonAlreadyHeld


def test_process_lease_is_exclusive_and_reacquirable_without_unlink(tmp_path) -> None:
    path = tmp_path / "v3.lock"
    first = ProcessLease.acquire(path)
    inode = path.stat().st_ino

    with pytest.raises(SingletonAlreadyHeld):
        ProcessLease.acquire(path)

    first.release()
    assert path.exists()
    assert path.stat().st_ino == inode
    second = ProcessLease.acquire(path)
    second.release()


def test_process_lease_file_is_private_and_contains_diagnostic_pid(tmp_path) -> None:
    path = tmp_path / "v3.lock"
    lease = ProcessLease.acquire(path)
    try:
        assert path.stat().st_mode & 0o777 == 0o600
        assert path.read_text().strip() == str(os.getpid())
    finally:
        lease.release()


def test_process_lease_rejects_symlink_lock_path(tmp_path) -> None:
    target = tmp_path / "target"
    target.write_text("not a lock")
    link = tmp_path / "v3.lock"
    link.symlink_to(target)

    with pytest.raises(OSError):
        ProcessLease.acquire(link)
