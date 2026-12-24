"""Atomicity + crash-safety guard for `save_index`
(feature 260710-learning-repair-p1 task 3).

`save_index` is the SOLE writer of index.json. A torn/partial write (crash or a
concurrent reader mid-write) would be committed and pushed to every clone by
autocommit. The fix serializes to a temp file in the same directory, fsyncs, and
os.replace()s onto index.json — atomic on a single filesystem. Stdlib only.
"""

from tests._paths import HAS_MODE_BITS

import ast
import glob
import inspect
import json
import os
import shutil
import stat
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

try:
    from tests._fixtures import REPO_ROOT, load_cli, build_synthetic_kb
except ImportError:  # discover -s tests puts tests/ on sys.path
    from _fixtures import REPO_ROOT, load_cli, build_synthetic_kb

if os.path.join(REPO_ROOT, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))

import agentware_lib.core.filelock as filelock  # noqa: E402
import agentware_lib.knowledge.index.indexread as indexread  # noqa: E402
import agentware_lib.knowledge.index.indexwrite as indexwrite  # noqa: E402


class AtomicSaveTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_cli()
        self.kdir = tempfile.mkdtemp(prefix="agentware-atomic-")
        self.addCleanup(shutil.rmtree, self.kdir, True)
        build_synthetic_kb(self.kdir)
        self.index = os.path.join(self.kdir, "index.json")

    def _tmps(self):
        return glob.glob(os.path.join(self.kdir, ".index.*.tmp"))

    def test_uses_atomic_replace(self):
        """The durable-write CALLS, read from the AST rather than the text.

        Narrowed at task 79, where the parity mutation sweep found this arm
        VACUOUS: it searched `inspect.getsource(save_index)` for the substrings
        `os.replace` and `fsync`, and the function's own DOCSTRING contains
        both. Replacing the entire temp-file + fsync + `os.replace` body with a
        truncating `open(path, "w")` -- the donor's non-atomic writer -- left
        this test GREEN. A source grep cannot tell an implementation from a
        sentence about one, so the assertion is now about the calls the
        function makes: the docstring is stripped and the names come from
        `ast`, which sees code only.
        """
        tree = ast.parse(textwrap.dedent(inspect.getsource(self.mod.save_index)))
        called = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                name = getattr(fn, "attr", None) or getattr(fn, "id", None)
                if name:
                    called.add(name)
        self.assertIn("replace", called,
                      "save_index must rename atomically (os.replace); calls "
                      "found: %s" % sorted(called))
        self.assertIn("fsync", called,
                      "save_index must fsync before replace; calls found: %s"
                      % sorted(called))

    def test_roundtrip_is_byte_canonical(self):
        data, err = self.mod.load_index(self.kdir)
        self.assertIsNone(err)
        self.mod.save_index(self.kdir, data)
        with open(self.index, encoding="utf-8") as f:
            raw = f.read()
        self.assertEqual(
            raw, json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            "atomic write must be byte-identical to the canonical format")
        self.assertEqual(self._tmps(), [], "no temp file left behind")

    def test_partial_write_leaves_original_intact(self):
        with open(self.index, "rb") as f:
            before = f.read()
        # A set is not JSON-serializable: json.dump raises mid-write, so the
        # temp file is discarded and os.replace never runs.
        with self.assertRaises(TypeError):
            self.mod.save_index(self.kdir, {"entries": {1, 2, 3}, "tags": {}})
        with open(self.index, "rb") as f:
            after = f.read()
        self.assertEqual(before, after,
                         "a failed save must not corrupt the live index.json")
        self.assertEqual(self._tmps(), [],
                         "a failed save must not leak a temp file")

    def _save_with_blocked_replace(self, failures, waits):
        """save_index while the first `failures` replaces are refused: attempts."""
        real, attempts = os.replace, []

        def replace(src, dst):
            attempts.append(dst)
            if len(attempts) <= failures:
                raise PermissionError(13, "Access is denied")
            real(src, dst)

        data, _ = self.mod.load_index(self.kdir)
        data["entries"][0]["summary"] = "after a blocked replace"
        with mock.patch.object(filelock, "BUSY_WAITS", waits), \
                mock.patch.object(filelock.time, "sleep"), \
                mock.patch.object(indexwrite.os, "replace", replace):
            try:
                self.mod.save_index(self.kdir, data)
            except PermissionError:
                return len(attempts), "raised"
        return len(attempts), "saved"

    def test_a_briefly_blocked_replace_is_retried(self):
        self.assertEqual(self._save_with_blocked_replace(2, (0, 0, 0)), (3, "saved"))
        with open(self.index, encoding="utf-8") as f:
            self.assertIn("after a blocked replace", f.read())

    def test_a_replace_that_stays_blocked_raises_and_leaks_nothing(self):
        self.assertEqual(self._save_with_blocked_replace(99, (0, 0)), (3, "raised"))
        self.assertEqual(self._tmps(), [])

    def test_posix_does_not_retry_a_refused_replace(self):
        self.assertEqual(self._save_with_blocked_replace(1, ()), (1, "raised"))

    def _load_while_refused(self, refusals, waits):
        """load_index while the first `refusals` opens fail: (attempts, outcome)."""
        real, attempts = open, []

        def refusing_open(path, *args, **kwargs):
            attempts.append(path)
            if len(attempts) <= refusals:
                raise PermissionError(13, "Permission denied")
            return real(path, *args, **kwargs)

        with mock.patch.object(filelock, "BUSY_WAITS", waits), \
                mock.patch.object(filelock.time, "sleep"), \
                mock.patch.object(indexread, "open", refusing_open, create=True):
            try:
                data, err = self.mod.load_index(self.kdir)
            except PermissionError:
                return len(attempts), "raised"
        return len(attempts), "loaded" if data and err is None else err

    def test_a_read_during_a_replace_waits_instead_of_crashing(self):
        self.assertEqual(self._load_while_refused(2, (0, 0, 0)), (3, "loaded"))

    def test_a_read_that_stays_refused_raises(self):
        self.assertEqual(self._load_while_refused(99, (0, 0)), (3, "raised"))
        self.assertEqual(self._load_while_refused(1, ()), (1, "raised"))

    @unittest.skipUnless(HAS_MODE_BITS, "needs permission bits")
    def test_preserves_existing_file_mode(self):
        os.chmod(self.index, 0o600)
        data, _ = self.mod.load_index(self.kdir)
        self.mod.save_index(self.kdir, data)
        self.assertEqual(stat.S_IMODE(os.stat(self.index).st_mode), 0o600,
                         "atomic replace must preserve the index's mode bits")


if __name__ == "__main__":
    unittest.main()
