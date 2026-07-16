"""Mandatory POSIX process singleton using one stable flock inode."""

from __future__ import annotations

import errno
import fcntl
import os
from pathlib import Path
from typing import Union


class SingletonAlreadyHeld(RuntimeError):
    pass


class ProcessLease:
    def __init__(self, path: Path, fd: int) -> None:
        self.path = path
        self._fd = fd

    @classmethod
    def acquire(cls, path: Union[str, Path]) -> "ProcessLease":
        lock_path = Path(path)
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_CLOEXEC"):
            raise RuntimeError("secure POSIX lock flags are unavailable")
        flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
        fd = os.open(str(lock_path), flags, 0o600)
        try:
            os.fchmod(fd, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EAGAIN):
                    raise SingletonAlreadyHeld(str(lock_path)) from None
                raise
            payload = f"{os.getpid()}\n".encode("ascii")
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, payload)
            os.fsync(fd)
            return cls(lock_path, fd)
        except BaseException:
            os.close(fd)
            raise

    def release(self) -> None:
        if self._fd < 0:
            return
        fd = self._fd
        self._fd = -1
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def __enter__(self) -> "ProcessLease":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.release()


__all__ = ["ProcessLease", "SingletonAlreadyHeld"]
