"""A small cross-process advisory file lock (standard library only).

Each acquire opens its own handle on the lock file, so the lock also serialises threads and
separate Ledger objects inside one process. Windows uses msvcrt.locking, other systems use flock.
"""
from __future__ import annotations

import os
import threading
import time

if os.name == "nt":  # pragma: no cover - exercised on Windows only
    import msvcrt

    def _try_lock(fd: int) -> bool:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:  # pragma: no cover - exercised on POSIX only
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


class LockTimeout(TimeoutError):
    pass


class FileLock:
    """Cross-process lock that is also a mutex between threads sharing this object.

    acquire() takes an in-process mutex first, so one FileLock instance can safely be used from many
    threads; the descriptor is private to the holder and released by the same holder.
    """

    def __init__(self, path, timeout: float = 10.0, poll: float = 0.005):
        self.path = os.fspath(path)
        self.timeout = timeout
        self.poll = poll
        self._mu = threading.Lock()
        self._fd: int | None = None

    def acquire(self) -> None:
        deadline = time.monotonic() + self.timeout
        if not self._mu.acquire(timeout=self.timeout):
            raise LockTimeout(f"could not lock {self.path} within {self.timeout}s")
        try:
            parent = os.path.dirname(os.path.abspath(self.path))
            os.makedirs(parent, exist_ok=True)
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                # the locked byte (offset 0) need not exist: both flock and LockFileEx allow locking past EOF
                while not _try_lock(fd):
                    if time.monotonic() >= deadline:
                        raise LockTimeout(f"could not lock {self.path} within {self.timeout}s")
                    time.sleep(self.poll)
            except BaseException:
                os.close(fd)
                raise
            self._fd = fd
        except BaseException:
            self._mu.release()
            raise

    def release(self) -> None:
        fd, self._fd = self._fd, None
        if fd is None:
            return
        try:
            _unlock(fd)
        finally:
            os.close(fd)
            self._mu.release()

    def __enter__(self) -> "FileLock":
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()
