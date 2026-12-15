"""One device lease shared by Python clients and their transport children."""
from __future__ import annotations

import fcntl
import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

SESSION_FD_ENV = "DELI_PRINTER_SESSION_FD"


def _acquire(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise RuntimeError("打印机正忙，请等待当前操作完成") from exc


@contextmanager
def device_session(*, inherit: bool = False):
    path = Path(tempfile.gettempdir()) / f"deli-label-printer-{os.getuid()}.lock"
    with path.open("a") as lock:
        inherited = os.environ.get(SESSION_FD_ENV) if inherit else None
        if inherited is None:
            _acquire(lock.fileno())
            yield lock.fileno()
            # Closing releases our reference, while a surviving transport child
            # keeps its lease. LOCK_UN would also unlock that child's OFD.
            return
        try:
            borrowed = os.dup(int(inherited))
        except (OSError, ValueError) as exc:
            raise RuntimeError("无效的打印机设备会话") from exc
        with os.fdopen(borrowed, "a") as lease:
            expected, actual = os.fstat(lock.fileno()), os.fstat(lease.fileno())
            if not stat.S_ISREG(actual.st_mode) or (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino):
                raise RuntimeError("打印机设备会话与锁文件不匹配")
            # A same-inode FD is insufficient: an independent open must still
            # contend, while flock on an inherited OFD preserves the parent's lock.
            _acquire(lease.fileno())
            yield lease.fileno()


def session_subprocess_args(fd: int) -> dict:
    return {
        "pass_fds": (fd,),
        "env": {**os.environ, SESSION_FD_ENV: str(fd)},
    }
