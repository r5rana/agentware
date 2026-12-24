"""Merge gates are POSIX shell commands on every platform."""

from tests._paths import TESTS_DIR

import os
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(TESTS_DIR)
if os.path.join(REPO, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(REPO, "scripts"))

import agentware_lib.core.gitio as gitio  # noqa: E402
import agentware_lib.features.fanout as fanout  # noqa: E402


class GatesRunInBashTest(unittest.TestCase):
    def _gate(self, cmd):
        with tempfile.TemporaryDirectory(prefix="aw gate ") as kb:
            return fanout._run_gate(cmd, REPO, kb), kb

    def test_a_script_path_and_a_quoted_variable_work(self):
        (rc, out), kb = self._gate(
            'scripts/agentware --help >/dev/null && echo "[$AGENTWARE_KNOWLEDGE_DIR]"')
        self.assertEqual((rc, out.strip()), (0, "[%s]" % kb))

    def test_a_failing_gate_is_reported(self):
        self.assertEqual(self._gate("! true")[0][0], 1)
        self.assertEqual(self._gate("exit 7")[0][0], 7)

    @unittest.skipUnless(os.name == "nt", "bash comes from Git only on Windows")
    def test_without_git_bash_the_gate_fails_and_says_why(self):
        with mock.patch.object(gitio.subprocess, "run", side_effect=OSError):
            rc, out = fanout._run_gate("true", REPO, REPO)
        self.assertEqual(rc, 1)
        self.assertIn("bash", out)


if __name__ == "__main__":
    unittest.main()
