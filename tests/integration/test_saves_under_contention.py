"""Saves that meet another process: a file held open, and members joining at once.

Windows refuses to replace a file another process has open. Every atomic writer
goes through `core.filelock.retry_busy`, and each is driven here against a real
open file. The file is let go a moment later, so the save must wait and succeed;
on POSIX the same calls succeed immediately.

Hermetic: temp directories only.
"""

from tests._paths import TESTS_DIR

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

SCRIPTS = os.path.join(os.path.dirname(TESTS_DIR), "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import agentware_lib.core.filelock as filelock  # noqa: E402
import agentware_lib.core.pkghome as pkghome  # noqa: E402
import agentware_lib.knowledge.relatecmd as relatecmd  # noqa: E402
import agentware_lib.ops.planauthor.planedit as planedit  # noqa: E402
import agentware_lib.ops.team as team  # noqa: E402
import agentware_lib.retrieval.bm25 as bm25  # noqa: E402

PROCESSES, JOINS = 4, 5

JOIN = """
import sys, time
sys.path.insert(0, sys.argv[1])
from agentware_lib.ops.team import _registry_add_member
while time.time() < float(sys.argv[3]):
    pass
for i in range(%d):
    assert _registry_add_member(sys.argv[2], sys.argv[4] + str(i), "t")[0]
""" % JOINS


class SavesUnderContentionTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="aw_saves_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        # The member-list lock lives beside config.env: never the operator's own.
        self.config = tempfile.mkdtemp(prefix="aw_saves_config_")
        self.addCleanup(shutil.rmtree, self.config, True)
        patch = mock.patch.object(team.config, "HOME_CONFIG",
                                  os.path.join(self.config, "config.env"))
        patch.start()
        self.addCleanup(patch.stop)

    def _save_while_open(self, path, save):
        """Run `save` while `path` is open for another 0.2 s; its new content."""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as f:
                f.write("before")
        reader = open(path, encoding="utf-8")
        timer = threading.Timer(0.2, reader.close)
        timer.start()
        try:
            save()
        finally:
            timer.join()
        leftovers = [n for n in os.listdir(os.path.dirname(path)) if ".tmp" in n]
        self.assertEqual(leftovers, [])
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_a_plan_save_waits_for_a_reader(self):
        path = os.path.join(self.dir, "plan.md")
        self.assertEqual("after", self._save_while_open(
            path, lambda: planedit._atomic_write(path, "after")))

    def test_a_search_cache_save_waits_for_a_reader(self):
        self.assertIn("after", self._save_while_open(
            bm25.bm25_cache_path(self.dir),
            lambda: bm25.write_bm25_cache(self.dir, {"key": "after"})))

    def test_a_link_save_waits_for_a_reader(self):
        path = os.path.join(self.dir, "entry.md")
        text = "---\nid: a\ntitle: A\n---\n\nbody\n"
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        fields, body = relatecmd.frontmatter.split_frontmatter(text)
        errors = []
        self.assertIn("see-also:b", self._save_while_open(path, lambda: errors.append(
            relatecmd._relate_write_md(path, "entry.md", text, fields, body,
                                       ["see-also:b"]))))
        self.assertEqual(errors, [None])

    def test_an_updater_state_save_waits_for_a_reader(self):
        path = os.path.join(self.dir, "state.json")
        # The permission check is not under test, and refuses every Windows file.
        with mock.patch.object(pkghome, "_pkg_assert_secure_path"):
            self.assertEqual("after", self._save_while_open(
                path, lambda: pkghome._pkg_secure_atomic_write(path, "after")))

    def test_a_member_save_waits_for_a_reader(self):
        team._registry_add_member(self.dir, "first", "t")
        saved = self._save_while_open(
            team.registry_path(self.dir),
            lambda: team._registry_add_member(self.dir, "second", "t"))
        self.assertIn("first", saved)
        self.assertIn("second", saved)

    def test_a_busy_member_list_is_never_mistaken_for_an_empty_one(self):
        team._registry_add_member(self.dir, "first", "t")
        real, calls = open, []

        def busy_once(path, *args, **kwargs):
            calls.append(path)
            if len(calls) == 1:
                raise PermissionError(13, "Permission denied")
            return real(path, *args, **kwargs)

        with mock.patch.object(filelock, "BUSY_WAITS", (0,)), \
                mock.patch.object(team, "open", busy_once, create=True):
            team._registry_add_member(self.dir, "second", "t")
        members = [m["user"] for m in team.load_registry(self.dir)["members"]]
        self.assertEqual(members, ["first", "second"])

    def test_joining_leaves_only_the_member_list_in_the_shared_repo(self):
        """Any other untracked file there makes every later `kb-git pull` skip."""
        team._registry_add_member(self.dir, "first", "t")
        found = [os.path.relpath(os.path.join(d, n), self.dir)
                 for d, _, names in os.walk(self.dir) for n in names]
        self.assertEqual(found, [os.path.relpath(team.registry_path(self.dir), self.dir)])

    def test_one_shared_repo_has_one_lock_however_it_is_spelled(self):
        lock = team._registry_lock_dir(self.dir)
        self.assertEqual(lock, team._registry_lock_dir(
            os.path.join(self.dir, "teams", "..") + os.sep))
        self.assertNotEqual(lock, team._registry_lock_dir(self.dir + "-other"))

    def test_members_joining_at_once_are_all_kept(self):
        go = repr(time.time() + 1.5)
        procs = [subprocess.Popen(
            [sys.executable, "-c", JOIN, SCRIPTS, self.dir, go, "p%d-" % k],
            stderr=subprocess.PIPE, universal_newlines=True,
            env=dict(os.environ, AGENTWARE_CONFIG_HOME=self.config))
            for k in range(PROCESSES)]
        for proc in procs:
            _, err = proc.communicate(timeout=60)
            self.assertEqual(proc.returncode, 0, err)
        members = team.load_registry(self.dir)["members"]
        self.assertEqual(len(members), PROCESSES * JOINS)


if __name__ == "__main__":
    unittest.main()
