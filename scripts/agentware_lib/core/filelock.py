"""agentware_lib.core.filelock — whole-file advisory locking on Windows (layer: core).

Owns: the `msvcrt`-backed stand-in for the slice of `fcntl` this package uses —
LOCK_EX / LOCK_UN / flock() — and windows_flock(), which a caller's guarded
`import fcntl` falls back to.
Does NOT own: any lock's scope, path or reentrancy (the index lock lives in
agentware_lib.knowledge.index.indexlock); POSIX locking, which stays on `fcntl`.
Layer deps: core -> stdlib only (imports nothing from agentware_lib).
Fan-in: 1 (modules that import this; see catalog/modules.json depended_on_by; regen: python3 tests/_manifest_gen.py --write).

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
    "LOCK_EX",
    "LOCK_UN",
    "flock",
    "windows_flock",
]
