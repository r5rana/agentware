"""Gate for tests/_commit_contributions.py -- commits after the pinned series.

Each arm is proven clean-then-red on ONE synthetic repository, like its sibling
`test_commit_series.py`: "zero findings" is also what a broken check prints.
"""

import datetime
import os
import sys
import unittest
from unittest import mock

from tests._paths import REPO_ROOT, TESTS_DIR

if TESTS_DIR not in sys.path:  # gate helpers are imported by bare name
    sys.path.insert(0, TESTS_DIR)

from tests import _commit_series as cs  # noqa: E402
from tests import _portability_store as ps  # noqa: E402
from tests.gates.test_commit_series import (  # noqa: E402
    BASE_TAG, DAY, EMAIL, GOOD, NAME, _fx, _iso, _kinds, _Sandbox)

OTHER = {"name": "Second Person", "email": "second@example.invalid"}


class _AfterTheSeries(unittest.TestCase):

    def setUp(self):
        self.box = _Sandbox()
        self.box.commit(GOOD)
        self.tip = self.box.git("rev-parse", "HEAD").strip()

    def fx(self, exemptions=()):
        return _fx(range={"base_ref": BASE_TAG, "head_ref": self.tip},
                   contributions={"head_ref": "HEAD",
                                  "subject_exemptions": list(exemptions)})

    def kinds(self, fx=None, **kw):
        return _kinds(cs.run_checks(self.box.root, fx or self.fx(), **kw))

    def raw(self, message, **env):
        base = {"GIT_AUTHOR_NAME": OTHER["name"], "GIT_AUTHOR_EMAIL": OTHER["email"],
                "GIT_COMMITTER_NAME": OTHER["name"],
                "GIT_COMMITTER_EMAIL": OTHER["email"],
                "GIT_AUTHOR_DATE": _iso(DAY), "GIT_COMMITTER_DATE": _iso(DAY)}
        base.update(env)
        self.box.git("commit", "-q", "--allow-empty", "-m", message, env=base)


class OpenContributionTest(_AfterTheSeries):
    """What a merged pull request looks like, and it is clean."""

    def test_another_author_and_a_forge_merge_are_clean(self):
        self.box.git("checkout", "-q", "-b", "pr")
        self.box.commit("fix(core): a change by a contributor", **OTHER)
        self.box.git("checkout", "-q", "main")
        self.box.git("merge", "-q", "--no-ff", "-m",
                     "Merge pull request #1 from second/pr", "pr",
                     env={"GIT_COMMITTER_NAME": "Forge",
                          "GIT_COMMITTER_EMAIL": "noreply@forge.example",
                          "GIT_AUTHOR_DATE": _iso(DAY),
                          "GIT_COMMITTER_DATE": _iso(DAY)})
        self.assertEqual([], self.kinds())

    def test_the_same_commits_inside_the_series_are_still_red(self):
        # The rules moved off the contributions, not out of the gate.
        self.box.commit("fix(core): a change by a contributor", **OTHER)
        self.box.merge_commit()
        kinds = self.kinds(_fx())
        self.assertIn("foreign_author_email", kinds)
        self.assertIn("not_linear", kinds)

    def test_a_merge_stamped_in_utc_is_not_before_its_eastern_author(self):
        # 20:00+05:30 is 14:30 UTC, so 15:00 UTC is later, though it sorts first.
        self.raw("fix(core): a change authored east of the forge",
                 GIT_AUTHOR_DATE=DAY + "T20:00:00+05:30",
                 GIT_COMMITTER_DATE=DAY + "T15:00:00+00:00")
        self.assertEqual([], self.kinds())


class StillRefusedTest(_AfterTheSeries):

    def setUp(self):
        super().setUp()
        self.box.commit("fix(core): a change by a contributor", **OTHER)
        self.assertEqual([], self.kinds(), "the probe is inert")

    def test_a_machine_address_is_named_in_either_role(self):
        self.raw("fix(core): a change from an unconfigured machine",
                 GIT_AUTHOR_EMAIL="me@laptop.local")
        self.assertEqual(["unpublishable_author_email"], self.kinds())
        self.raw("fix(core): a second one, on the committer side",
                 GIT_COMMITTER_EMAIL="me@build.internal")
        self.assertIn("unpublishable_committer_email", self.kinds())

    def test_a_trailer_and_a_strangers_address_are_named(self):
        self.raw("fix(core): a change with a second author\n\n"
                 "Co-Authored-By: A Tool <tool@vendor.example>")
        self.assertEqual(["attribution_trailer", "foreign_address_in_message"],
                         self.kinds())

    def test_a_tool_attribution_line_is_named(self):
        self.raw("fix(core): a change a tool wrote\n\nGenerated with SomeTool")
        self.assertEqual(["attribution_trailer"], self.kinds())

    def test_a_future_date_is_named(self):
        day = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
        self.box.commit("fix(core): a change from the future", day=day, **OTHER)
        self.assertIn("dated_in_the_future", self.kinds())

    def test_a_commit_made_before_it_was_authored_is_named(self):
        self.box.commit("fix(core): committed before it was authored",
                        author_hour=18, committer_hour=6, **OTHER)
        self.assertEqual(["committer_precedes_author"], self.kinds())

    def test_a_bad_subject_is_named_unless_exempted(self):
        bad = "made the retrieval ladder faster than before"
        self.box.commit(bad, **OTHER)
        self.assertEqual(["non_conventional_subject"], self.kinds())
        row = {"subject": bad, "reason": "published history, kept verbatim here"}
        self.assertEqual([], self.kinds(self.fx([row])))
        self.assertTrue(cs.schema_errors(self.fx([dict(row, reason="legacy")])))

    def test_a_rewritten_history_is_named(self):
        # A force-push that drops the published series.
        self.box.git("checkout", "-q", "-B", "main", BASE_TAG)
        self.box.commit("fix(core): history rebuilt without the series")
        self.assertIn("series_not_in_history", self.kinds())


class LiveContributionsTest(unittest.TestCase):

    def test_the_shipped_series_is_pinned_and_contributions_are_graded(self):
        fx = cs.load_fixture()
        self.assertRegex(fx["range"]["head_ref"], r"^[0-9a-f]{40}$")
        self.assertEqual("HEAD", fx["contributions"]["head_ref"])
        report = cs.run_checks(REPO_ROOT, fx, (cs.CONTRIBUTIONS,))
        self.assertEqual([], report["findings"], cs._render(report))


class TopicBranchTest(_AfterTheSeries):
    """The object-store gate on a local branch that is not merged yet."""

    def store(self):
        with mock.patch.object(ps, "load_fixture", return_value=self.fx()):
            return ps.check(self.box.root)

    def side(self, start, **env):
        self.box.git("checkout", "-q", "-b", "side", start)
        self.raw("feat(core): work on a side branch", **env)
        self.box.git("checkout", "-q", "main")

    def test_a_topic_branch_on_the_whole_series_may_have_another_author(self):
        self.side(self.tip)
        report = self.store()
        self.assertEqual([], report["findings"])
        self.assertEqual(1, report["meta"]["topic"])

    def test_a_topic_branch_with_a_machine_address_is_still_red(self):
        self.side(self.tip, GIT_AUTHOR_EMAIL="someone@laptop.local")
        self.assertEqual(["unpublishable_author_email"],
                         [f["kind"] for f in self.store()["findings"]])

    def test_a_branch_cut_before_the_series_ended_is_still_red(self):
        # The leak this gate exists for: a backup of superseded history.
        self.side(BASE_TAG)
        self.assertEqual({ps.FOREIGN_AUTHOR, ps.FOREIGN_COMMITTER},
                         {f["kind"] for f in self.store()["findings"]})


if __name__ == "__main__":
    unittest.main()
