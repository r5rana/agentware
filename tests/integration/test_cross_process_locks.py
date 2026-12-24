"""The prefer-queue, updater-state, skill-sync and dream locks, across processes.

Each once fell back to no lock, or crashed, where `fcntl` is missing (Windows).
These run on every platform, because the promise is the same on every platform:
several processes doing a read-modify-write lose no update, and exactly one takes
a contended or abandoned dream lock.

Hermetic: every worker gets a throwaway HOME and works in a temp directory.
"""

from tests._paths import TESTS_DIR

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

SCRIPTS = os.path.join(os.path.dirname(TESTS_DIR), "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import agentware_lib.features.dreamgate as dreamgate  # noqa: E402

PROCESSES, ROUNDS = 4, 15

PRELUDE = """
import os, sys, time
sys.path.insert(0, sys.argv[1])
work, go = sys.argv[2], float(sys.argv[3])
"""

COUNT = PRELUDE + """
%s
path = os.path.join(work, "count")
while time.time() < go:
    pass
for _ in range(""" + str(ROUNDS) + """):
    with lock():
        with open(path) as f:
            n = int(f.read())
        time.sleep(0.001)
        with open(path, "w") as f:
            f.write(str(n + 1))
"""

LOCKS = {
    "prefer-queue": "import agentware_lib.ops.preferqueue as m\n"
                    "lock = lambda: m._prefer_queue_lock(os.path.join(work, 'q'))",
    "updater-state": "from agentware_lib.core.pkgstate import _pkg_state_lock as lock",
    "skill-sync": "import agentware_lib.features.skillsync as m\n"
                  "m._skill_lock_path = lambda: os.path.join(work, 'skills')\n"
                  "lock = m._skill_sync_lock",
}

ACQUIRE = PRELUDE + """
from agentware_lib.features.dreamgate import dream_acquire_lock
while time.time() < go:
    pass
print("won" if dream_acquire_lock(work) else "refused", flush=True)
sys.stdin.read()  # stay alive, so the winner's lock is never an abandoned one
"""


class CrossProcessLockTest(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="aw_xproc_")
        self.addCleanup(shutil.rmtree, self.work, True)

    def _spawn(self, code):
        env = dict(os.environ, HOME=self.work, USERPROFILE=self.work)
        go = repr(time.time() + 1.5)
        return [subprocess.Popen(
            [sys.executable, "-c", code, SCRIPTS, self.work, go], env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            universal_newlines=True) for _ in range(PROCESSES)]

    def _dead_pid(self):
        proc = subprocess.Popen([sys.executable, "-c", ""])
        proc.wait()
        return proc.pid

    def test_no_update_is_lost(self):
        for name, setup in LOCKS.items():
            with self.subTest(lock=name):
                count = os.path.join(self.work, "count")
                with open(count, "w") as f:
                    f.write("0")
                for proc in self._spawn(COUNT % setup):
                    _, err = proc.communicate(timeout=60)
                    self.assertEqual(proc.returncode, 0, err)
                with open(count) as f:
                    self.assertEqual(int(f.read()), PROCESSES * ROUNDS)

    def test_exactly_one_process_takes_the_dream_lock(self):
        path = dreamgate._dream_lock_path(self.work)
        for abandoned in (False, True):
            with self.subTest(abandoned=abandoned):
                if os.path.exists(path):
                    os.remove(path)
                if abandoned:
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "w") as f:
                        json.dump({"pid": self._dead_pid(), "mtime": time.time()}, f)
                procs = self._spawn(ACQUIRE)
                answers = [p.stdout.readline().strip() for p in procs]
                for proc in procs:
                    proc.communicate(timeout=60)
                self.assertEqual(sorted(answers),
                                 ["refused"] * (PROCESSES - 1) + ["won"])

    def test_a_liveness_check_is_right_and_leaves_the_process_running(self):
        proc = subprocess.Popen([sys.executable, "-c", "input()"],
                                stdin=subprocess.PIPE)
        self.assertTrue(dreamgate._dream_pid_alive(proc.pid))
        self.assertTrue(dreamgate._dream_pid_alive(os.getpid()))
        time.sleep(0.3)
        self.assertIsNone(proc.poll(), "the check stopped the process")
        # `proc` still holds a handle after exit, which on Windows keeps the pid
        # openable: it must read as dead all the same.
        proc.communicate(b"\n")
        self.assertFalse(dreamgate._dream_pid_alive(proc.pid))

    @unittest.skipUnless(os.name == "nt", "os.kill is the right probe on POSIX")
    def test_the_windows_check_never_sends_a_signal(self):
        with mock.patch.object(dreamgate.os, "kill") as kill:
            self.assertTrue(dreamgate._dream_pid_alive(os.getpid()))
        kill.assert_not_called()


if __name__ == "__main__":
    unittest.main()
