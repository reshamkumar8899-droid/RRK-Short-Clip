"""One automatic run at a time, and a way for the app to see that one is running.

Kept free of other imports: the web backend runs in its own small environment.
"""

from __future__ import annotations

import contextlib
import os
import time
from pathlib import Path


@contextlib.contextmanager
def hold(path: Path, wait: float = 2.0):
    """Yield True while holding the lock, or False when another run has it.

    The system drops the lock even after a crash. `wait` outlasts `is_running`,
    which takes the same lock for an instant to look.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        until = time.monotonic() + wait
        while not (held := _lock(handle)) and time.monotonic() < until:
            time.sleep(0.1)
        yield held


def is_running(path: Path) -> bool:
    if not path.exists():
        return False
    with hold(path, wait=0) as free:
        return not free


def _lock(handle) -> bool:
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True
