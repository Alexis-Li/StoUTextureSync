"""Cross-process write exclusion for one source-image directory."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

LOCK_NAME = ".stou_texture_sync.lock"


class LockBusy(RuntimeError):
    pass


def _open_lock(path, flags):
    # Only create a new directory entry. Never create a missing symlink target.
    try:
        return os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))


def _lock_byte(handle, acquire: bool) -> None:
    handle.seek(0)
    if sys.platform == "win32":
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK if acquire else msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB if acquire else fcntl.LOCK_UN)


class TargetLock:
    def __init__(self, directory: str):
        self.path = os.path.join(directory, LOCK_NAME)
        self._handle = None

    def acquire(self, owner: str) -> None:
        """Keep owner for callers. The OS lock needs no data, even on an empty file."""
        if self._handle is not None:
            raise RuntimeError("target lock is already acquired")
        if Path(self.path).is_symlink():
            raise OSError("target lock file cannot be a symbolic link")
        handle = open(self.path, "rb", opener=_open_lock)
        try:
            info = os.fstat(handle.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or not os.path.samestat(info, os.lstat(self.path))):
                raise OSError("target lock must be a regular file with no links")
            try:
                _lock_byte(handle, acquire=True)
            except OSError as exc:
                raise LockBusy("另一个写入方持有目标目录锁") from exc
        except BaseException:
            handle.close()
            raise
        self._handle = handle

    def release(self) -> None:
        if self._handle is None:
            return
        try:
            _lock_byte(self._handle, acquire=False)
        finally:
            try:
                self._handle.close()
            finally:
                self._handle = None

    def __enter__(self):
        self.acquire("context")
        return self

    def __exit__(self, *exc):
        self.release()
