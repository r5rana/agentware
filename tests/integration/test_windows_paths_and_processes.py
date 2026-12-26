"""Paths, child processes and installed skills behave the same on Windows.

Each case failed there only. All of them run everywhere, except where the test
says why it cannot. Hermetic: temp directories and a temp HOME.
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

REPO = os.path.dirname(TESTS_DIR)
if os.path.join(REPO, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(REPO, "scripts"))

import agentware_lib.core.gitio as gitio  # noqa: E402
import agentware_lib.core.paths as paths  # noqa: E402
import agentware_lib.features.pkgapply as pkgapply  # noqa: E402
import agentware_lib.knowledge.privacy as privacy  # noqa: E402
import agentware_lib.ops.plangraph as plangraph  # noqa: E402

SLEEP = "import time; time.sleep(60)"


class WindowsPathsAndProcessesTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="aw_winpath_")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_a_drive_path_is_a_plan_target(self):
        for path in ("C:\\code\\app", "D:/code/app", "/code/app"):
            with self.subTest(path=path):
                plan = "## Target packages\n\n- %s\n" % path
                self.assertEqual(plangraph.plan_target_dirs(plan), [path])
        for text in ("C:relative", "Note: not a path", "TODO"):
            with self.subTest(text=text):
                plan = "## Target packages\n\n- %s\n" % text
                self.assertEqual(plangraph.plan_target_dirs(plan), [])

    def test_a_windows_home_is_found_and_redacted_however_it_is_spelled(self):
        home = "C:\\Users\\someone"
        for text in (home + "\\kb", "C:/Users/someone/kb",
                     json.dumps({"path": home + "\\kb"})):
            with self.subTest(text=text):
                with open(os.path.join(self.dir, "f.json"), "w") as f:
                    f.write(text)
                self.assertEqual(len(privacy.scan_personal_data(self.dir, [home])), 1)
                redacted = privacy.redact_operator_identity(text, [home])
                self.assertIn("<redacted-home>", redacted)
                self.assertNotIn("someone", redacted)

    def test_a_timed_out_command_and_its_children_are_stopped(self):
        pid_file = os.path.join(self.dir, "pid")
        parent = ("import subprocess, sys\n"
                  "child = subprocess.Popen([sys.executable, '-c', %r])\n"
                  "open(%r, 'w').write(str(child.pid))\n"
                  "child.wait()\n" % (SLEEP, pid_file))
        proc = subprocess.Popen([sys.executable, "-c", parent],
                                start_new_session=True)
        deadline = time.time() + 20
        while time.time() < deadline and not (
                os.path.exists(pid_file) and os.path.getsize(pid_file)):
            time.sleep(0.05)
        with open(pid_file) as f:
            child = int(f.read())
        gitio._kill_tree(proc)
        proc.wait(timeout=20)
        from agentware_lib.features.dreamgate import _dream_pid_alive
        while time.time() < deadline and _dream_pid_alive(child):
            time.sleep(0.05)
        self.assertFalse(_dream_pid_alive(child), "the child outlived its parent")

    def test_a_smoke_step_that_hangs_reports_a_timeout(self):
        rc, detail = pkgapply._pkg_run_bounded(
            [sys.executable, "-c", SLEEP], self.dir, None, 1)
        self.assertEqual((rc, detail), (124, "timed out after 1s"))

    def test_the_cli_can_be_started_by_its_path(self):
        env = dict(os.environ, HOME=self.dir, USERPROFILE=self.dir)
        proc = subprocess.run(paths.cli_argv() + ["--help"], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_posix_still_runs_the_cli_by_its_own_shebang(self):
        with mock.patch.object(paths.os, "name", "posix"):
            self.assertEqual(paths.cli_argv("/x/agentware"), ["/x/agentware"])

    def test_a_skill_with_crlf_survives_an_index_rebuild(self):
        kdir = os.path.join(self.dir, "kb")
        os.makedirs(kdir)
        with open(os.path.join(kdir, "index.json"), "w") as f:
            json.dump({"entries": [], "tags": {}}, f)
        source = os.path.join(self.dir, "demo-skill")
        os.makedirs(source)
        with open(os.path.join(source, "SKILL.md"), "wb") as f:
            f.write(b"---\r\nname: demo-skill\r\ndescription: A demo.\r\n---\r\n\r\nBody\r\n")
        env = dict(os.environ, HOME=self.dir, USERPROFILE=self.dir,
                   AGENTWARE_KNOWLEDGE_DIR=kdir)
        for args in (["skill", "add", "--source", source, "--allow-external"],
                     ["index", "rebuild"]):
            proc = subprocess.run(paths.cli_argv() + args, env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(proc.returncode, 0, proc.stdout)
        with open(os.path.join(kdir, "index.json"), encoding="utf-8") as f:
            entries = json.load(f)["entries"]
        self.assertEqual([e["path"] for e in entries], ["skills/demo-skill/SKILL.md"])


if __name__ == "__main__":
    unittest.main()
