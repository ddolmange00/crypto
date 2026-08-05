"""runtime.lock status reports the real flock, not persistent PID text."""

from __future__ import annotations

import fcntl
import os

from scripts.ops.crypto_ctl import lock_is_held


def test_persistent_unlocked_lock_file_is_not_reported_as_held(tmp_path) -> None:
    path = tmp_path / "runtime.lock"
    path.write_text("87913", encoding="ascii")

    assert lock_is_held(path) is False


def test_actively_held_flock_is_reported_as_held(tmp_path) -> None:
    path = tmp_path / "runtime.lock"
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert lock_is_held(path) is True
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
