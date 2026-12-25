"""RESOLVER on Windows — `scripts/aw-knowledge-dir` reads drive and UNC paths.

Runner:  python3 -m unittest tests.integration.test_resolver_windows -v

Split from test_resolver_parity.py, whose matrix drives both engines on the
host's own path rules. This file simulates Git Bash on any host.
"""

import ntpath
import os
import shutil
import subprocess
import tempfile
import unittest

try:
    from tests.integration.test_resolver_parity import BASH_RESOLVER, _clean_env
except ImportError:
    from test_resolver_parity import BASH_RESOLVER, _clean_env


class TestWindowsPaths(unittest.TestCase):
    """Git Bash: a drive or UNC path is absolute, as it is to Windows python.

    `init` persists `os.path.abspath(...)`, i.e. `C:\\...` there. Read as relative,
    it sent every hook write to `<cwd>/C:\\...`, an untracked folder in the checkout.

    `ntpath` is the oracle: it IS os.path on Windows and imports everywhere. bash
    takes OSTYPE from the environment, so this arm runs on every host. It needs no
    symlink, which an unprivileged Windows user cannot create.
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aw_resolver_win_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def resolve(self, ostype="msys", **keys):
        """The script's stdout, with config.env isolated to an empty temp dir."""
        env = _clean_env(HOME=self.tmp, OSTYPE=ostype,
                         AGENTWARE_CONFIG_HOME=self.tmp, **keys)
        proc = subprocess.run([shutil.which("bash"), BASH_RESOLVER],
                              capture_output=True, text=True, env=env, cwd=self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.strip()

    def test_absolute_windows_paths_match_ntpath(self):
        for raw in ("C:\\Users\\me\\kb", "C:/Users/me/kb", "c:\\me\\x\\..\\kb\\",
                    "D:\\", "C:\\..\\kb", "C:\\\\me//kb", "C:\\with space\\kb",
                    "\\\\host\\share\\kb"):
            with self.subTest(raw=raw):
                self.assertEqual(self.resolve(AGENTWARE_KNOWLEDGE_DIR=raw),
                                 ntpath.normpath(raw).replace("\\", "/"))

    def test_newer_git_for_windows_reports_cygwin(self):
        self.assertEqual(self.resolve("cygwin", AGENTWARE_KNOWLEDGE_DIR="C:\\me\\kb"),
                         "C:/me/kb")

    def test_config_env_pointer_as_init_writes_it(self):
        with open(os.path.join(self.tmp, "config.env"), "w") as fh:
            fh.write("AGENTWARE_KNOWLEDGE_DIR=C:\\Users\\me\\kb\n")
        self.assertEqual(self.resolve(), "C:/Users/me/kb")

    def test_backslash_tilde_expands_like_a_slash_tilde(self):
        self.assertEqual(self.resolve(AGENTWARE_KNOWLEDGE_DIR="~\\kb"),
                         self.resolve(AGENTWARE_KNOWLEDGE_DIR="~/kb"))

    def test_org_root_and_absolute_team(self):
        self.assertEqual(self.resolve(AGENTWARE_ORG_ROOT="C:\\org",
                                      AGENTWARE_TEAM="infra"), "C:/org/teams/infra")
        self.assertEqual(self.resolve(AGENTWARE_ORG_ROOT="C:\\org",
                                      AGENTWARE_TEAM="D:\\kb"), "D:/kb")

    def test_posix_still_reads_a_drive_path_as_relative(self):
        """posixpath has no drives; treating one as absolute would fork parity."""
        for raw in ("C:\\kb", "C:/kb"):
            with self.subTest(raw=raw):
                out = self.resolve(ostype="linux-gnu", AGENTWARE_KNOWLEDGE_DIR=raw)
                self.assertTrue(out.startswith("/") and out.endswith("/" + raw), out)


if __name__ == "__main__":
    unittest.main()
