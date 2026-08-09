"""Mandatory process singleton using one stable lock file inode.

POSIX: ``fcntl.flock(LOCK_EX | LOCK_NB)`` with ``O_NOFOLLOW`` / ``O_CLOEXEC``.
Windows: ``msvcrt.locking(LK_NBLCK)`` on the first byte of the same path.

Contract (both platforms):
  * exclusive non-blocking acquire → ``SingletonAlreadyHeld`` if already held
  * release does **not** unlink the lock file (stable path / forensic PID text)
  * diagnostic PID written into the file while held
  * symlink lock paths are rejected
"""

from __future__ import annotations

import errno
import os
import sys
from pathlib import Path
from typing import Union

_IS_WINDOWS = sys.platform == "win32"

if _IS_WINDOWS:
    import msvcrt
else:
    import fcntl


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
        if _IS_WINDOWS:
            return cls._acquire_windows(lock_path)
        return cls._acquire_posix(lock_path)

    @classmethod
    def _acquire_posix(cls, lock_path: Path) -> "ProcessLease":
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

    @classmethod
    def _acquire_windows(cls, lock_path: Path) -> "ProcessLease":
        # Reject symlink / reparse-point lock paths (POSIX O_NOFOLLOW analogue).
        if lock_path.exists() and lock_path.is_symlink():
            raise OSError(errno.ELOOP, "symlink lock path rejected", str(lock_path))

        flags = os.O_RDWR | os.O_CREAT
        if hasattr(os, "O_BINARY"):
            flags |= os.O_BINARY
        fd = os.open(str(lock_path), flags, 0o600)
        try:
            # msvcrt.locking needs a non-empty region. Seed a single byte only when
            # the file is empty — never rewrite PID until we actually hold the lock
            # (otherwise a contender would corrupt the holder's forensic PID text).
            # Layout: byte0 = lock pad (other processes cannot touch this region),
            # bytes1+ = diagnostic PID text (readable without violating the lock).
            if os.fstat(fd).st_size < 1:
                os.write(fd, b"\0")
                os.fsync(fd)
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError:
                raise SingletonAlreadyHeld(str(lock_path)) from None
            body = f"{os.getpid()}\n".encode("ascii")
            payload = b"\0" + body
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, payload)
            os.ftruncate(fd, len(payload))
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
            if _IS_WINDOWS:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def __enter__(self) -> "ProcessLease":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.release()


def try_probe_lock_held(path: Union[str, Path]) -> bool:
    """Return True if another process currently holds the singleton lock.

    Used by ops status (``crypto_ctl.lock_is_held``). Does not leave a held lock
    behind: a successful probe lock is released immediately.
    """
    lock_path = Path(path)
    if not lock_path.exists():
        return False
    if _IS_WINDOWS:
        flags = os.O_RDWR
        if hasattr(os, "O_BINARY"):
            flags |= os.O_BINARY
        try:
            fd = os.open(str(lock_path), flags)
        except OSError:
            return False
        try:
            if os.fstat(fd).st_size < 1:
                return False
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError:
                return True
            try:
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            return False
        finally:
            os.close(fd)

    try:
        fd = os.open(str(lock_path), os.O_RDWR)
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN):
                return True
            raise
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


__all__ = ["ProcessLease", "SingletonAlreadyHeld", "try_probe_lock_held"]
