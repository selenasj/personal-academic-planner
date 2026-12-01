"""Cross-platform non-blocking file lock for the local server."""
from contextlib import contextmanager
import errno
import os


class SessionBusy(Exception):
    """Raised when another local server process already holds the lock."""


@contextmanager
def session_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            if os.name == "nt":
                import msvcrt
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise SessionBusy from None
            raise
        yield
    finally:
        os.close(descriptor)
