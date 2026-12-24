"""agentware_lib.core.filelock — Windows file locking and busy-file retries (layer: core).

Owns: the `msvcrt`-backed stand-in for the slice of `fcntl` this package uses —
LOCK_EX / LOCK_UN / flock() — and windows_flock(), which a caller's guarded
`import fcntl` falls back to; and retry_busy(), for a file another process has open.
Does NOT own: any lock's scope, path or reentrancy (the index lock lives in
agentware_lib.knowledge.index.indexlock); POSIX locking, which stays on `fcntl`.
Layer deps: core -> stdlib only (imports nothing from agentware_lib).
Fan-in: 13 (modules that import this; see catalog/modules.json depended_on_by; regen: python3 tests/_manifest_gen.py --write).

Shaped like `fcntl` so a call site keeps one code path: only its import fallback
changes, and POSIX runs the lines it always ran.

Two `msvcrt.locking` differences are absorbed here:
  * its blocking mode gives up after about ten seconds, which a caller would read
    as "no lock available" and carry on unlocked. flock() polls the non-blocking
    mode instead and waits as long as `fcntl.flock` would;
  * it locks bytes at the CURRENT file position, so every call seeks to 0 first.

The OS drops the lock when its holder exits, so a crash cannot strand a waiter.
"""

import errno
import os
import sys
import time

try:
    import msvcrt as _msvcrt
except ImportError:  # POSIX
    _msvcrt = None

#: The `fcntl` operation names, with values private to this module.
LOCK_EX = 2
LOCK_UN = 8

#: Seconds between attempts while another process holds the lock.
_POLL_SECONDS = 0.02

#: What `msvcrt.locking` raises for "someone else holds it", and nothing else.
_CONTENDED = (errno.EACCES, errno.EDEADLK, getattr(errno, "EDEADLOCK", errno.EDEADLK))

#: Waits between attempts at a busy file, about 2 s in all. Windows refuses to
#: replace a file while any process has it open, and to open it while it is being
#: replaced; both pass in milliseconds. Many short waits, because a file under
#: constant use is free only briefly. POSIX refuses neither, so a PermissionError
#: there is real and is raised at once.
BUSY_WAITS = (0.01,) * 150 if os.name == "nt" else ()


def retry_busy(operation, *args, **kwargs):
    """operation(*args, **kwargs), retried on Windows while the file is busy."""
    for wait in BUSY_WAITS:
        try:
            return operation(*args, **kwargs)
        except PermissionError:
            time.sleep(wait)
    return operation(*args, **kwargs)


def flock(fd, operation):
    """Take (LOCK_EX, waiting for as long as it is held) or drop (LOCK_UN) the lock.

    Raises OSError for anything other than contention, as `fcntl.flock` does.
    """
    if operation == LOCK_UN:
        os.lseek(fd, 0, os.SEEK_SET)
        _msvcrt.locking(fd, _msvcrt.LK_UNLCK, 1)
        return
    while True:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            _msvcrt.locking(fd, _msvcrt.LK_NBLCK, 1)
            return
        except OSError as exc:
            if exc.errno not in _CONTENDED:
                raise
        time.sleep(_POLL_SECONDS)


def windows_flock():
    """This module where `msvcrt` exists, else None (the callers' "no lock" value)."""
    return sys.modules[__name__] if _msvcrt is not None else None


_EXPORTS = [
    "BUSY_WAITS",
    "retry_busy",
    "LOCK_EX",
    "LOCK_UN",
    "flock",
    "windows_flock",
]
