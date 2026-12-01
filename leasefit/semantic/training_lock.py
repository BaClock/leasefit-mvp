"""Linux container locks. Kernel releases locks on crash; no stale PID cleanup."""
from contextlib import contextmanager
import fcntl
from pathlib import Path


@contextmanager
def exclusive(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('Another training/evaluation process holds this run or GPU lock') from None
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
