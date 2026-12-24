"""Owning unit file for `agentware_lib.core.filelock` (R-MOD-06).

The logic arms drive flock() against a FAKE `msvcrt`, so they run on every host.
The real arms use the operating system's lock and need Windows.
"""

from tests._paths import REPO_ROOT

import errno
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

SCRIPTS = os.path.join(REPO_ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import agentware_lib.core.filelock as filelock  # noqa: E402


class FakeMsvcrt:
    """Raises each queued errno in turn, then succeeds; records (mode, offset)."""

    LK_NBLCK, LK_UNLCK = 2, 0

    def __init__(self, *errnos):
        self.errnos = list(errnos)
        self.calls = []

    def locking(self, fd, mode, nbytes):
        self.calls.append((mode, os.lseek(fd, 0, os.SEEK_CUR), nbytes))
        if self.errnos:
            code = self.errnos.pop(0)
            raise OSError(code, os.strerror(code))


class FlockLogicTest(unittest.TestCase):
    def setUp(self):
        fh = tempfile.TemporaryFile()
        self.addCleanup(fh.close)
        fh.write(b"not at offset zero")
        fh.flush()
        self.fd = fh.fileno()

    def run_flock(self, fake, operation=filelock.LOCK_EX):
        with mock.patch.object(filelock, "_msvcrt", fake), \
                mock.patch.object(filelock.time, "sleep") as sleep:
            filelock.flock(self.fd, operation)
        return sleep.call_count

    def test_contention_is_waited_out_past_msvcrts_own_ten_tries(self):
        fake = FakeMsvcrt(*[errno.EACCES] * 40)
        self.assertEqual(self.run_flock(fake), 40)
        self.assertEqual(len(fake.calls), 41)

    def test_any_other_error_is_raised_not_retried(self):
        fake = FakeMsvcrt(errno.EBADF)
        with self.assertRaises(OSError):
            self.run_flock(fake)
        self.assertEqual(len(fake.calls), 1)

    def test_lock_and_unlock_name_the_same_byte(self):
        fake = FakeMsvcrt()
        self.run_flock(fake)
        os.lseek(self.fd, 5, os.SEEK_SET)
        self.run_flock(fake, filelock.LOCK_UN)
        self.assertEqual(fake.calls, [(fake.LK_NBLCK, 0, 1), (fake.LK_UNLCK, 0, 1)])

    def test_windows_flock_is_none_without_msvcrt(self):
        with mock.patch.object(filelock, "_msvcrt", None):
            self.assertIsNone(filelock.windows_flock())
        with mock.patch.object(filelock, "_msvcrt", FakeMsvcrt()):
            self.assertIs(filelock.windows_flock(), filelock)


_HOLDER = (
    "import sys, time\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "import agentware_lib.core.filelock as fl\n"
    "f = open(sys.argv[2], 'a+')\n"
    "fl.flock(f.fileno(), fl.LOCK_EX)\n"
    "print('held', flush=True)\n"
    "time.sleep(float(sys.argv[3]))\n"
)


@unittest.skipUnless(os.name == "nt", "the operating system's own lock: Windows only")
class RealLockTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "x.lock")

    def hold(self, seconds):
        """A separate process holding the lock; returns once it has it."""
        proc = subprocess.Popen(
            [sys.executable, "-c", _HOLDER, SCRIPTS, self.path, str(seconds)],
            stdout=subprocess.PIPE, text=True)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        self.assertEqual(proc.stdout.readline().strip(), "held")
        return proc

    def acquire(self):
        """Seconds this process waited for the lock."""
        with open(self.path, "a+") as fh:
            start = time.monotonic()
            filelock.flock(fh.fileno(), filelock.LOCK_EX)
            waited = time.monotonic() - start
            filelock.flock(fh.fileno(), filelock.LOCK_UN)
        return waited

    def test_a_second_process_waits_for_the_first(self):
        self.hold(1.0)
        self.assertGreater(self.acquire(), 0.5)

    def test_a_killed_holder_does_not_strand_the_waiter(self):
        proc = self.hold(60)
        proc.kill()
        proc.wait()
        self.assertLess(self.acquire(), 10)


if __name__ == "__main__":
    unittest.main()
