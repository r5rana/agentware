"""The `contributions` arm of the commit-series gate: commits AFTER the series.

`_commit_series.py` audits one finished, single-author, linear series. Its range
used to end at `HEAD`, so once that series was published every later commit was
audited as part of it: a merged pull request was a "foreign identity" and its
merge commit "not linear", and the branch could only be green while exactly one
person committed to it. An open repository has many authors and merges their
work, so those two rules are properties of the SERIES, not of the repository.

The series is now pinned at both ends and keeps every rule. This module grades
what follows, and drops ONLY those two rules:

  history   the published series is still an ancestor of the branch, so a
            force-push that drops or rewrites it reddens.
  identity  any author is welcome, but each identity must be publishable: a name,
            and an address that is not the `user@host.local` git invents from a
            machine name when nobody configured one. Attribution trailers and
            other people's addresses in a message stay refused.
  window    no future date, no date before the branch point, and never committed
            before it was authored.
  message   every non-merge subject describes an engineering change. A merge
            subject is written by the forge and exempt; a merge of more than two
            parents is refused.

Stdlib only. READ-ONLY.
"""

import datetime
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:  # the corpus's dual-import seam: ONE module object, whichever spelling wins
    from tests import _commit_series as cs
except ImportError:  # pragma: no cover - direct-script invocation
    import _commit_series as cs

#: Hosts that name a machine or a private network, never a mailbox.
PRIVATE_HOST_RE = re.compile(
    r"(^|\.)(local|localdomain|localhost|lan|internal|intranet|home|corp)$",
    re.IGNORECASE)


def is_ancestor(repo, older, newer):
    return subprocess.run(
        ["git", "-C", repo, "merge-base", "--is-ancestor",
         "%s^{commit}" % older, "%s^{commit}" % newer],
        capture_output=True).returncode == 0


def _address_problem(address):
    if not cs.EMAIL_RE.fullmatch(address):
        return "is not a mailbox address"
    if PRIVATE_HOST_RE.search(address.rsplit("@", 1)[1]):
        return "names a private machine or network, not a mailbox"
    return None


def authorship_findings(commit):
    """A name and a publishable address for both roles, whoever they are."""
    found = []
    for role in ("author", "committer"):
        if not commit["%s_name" % role].strip():
            found.append(cs.finding(cs.CONTRIBUTIONS, "unnamed_%s" % role,
                                    cs._short(commit), "%s has no name" % role))
        problem = _address_problem(commit["%s_email" % role])
        if problem:
            found.append(cs.finding(
                cs.CONTRIBUTIONS, "unpublishable_%s_email" % role,
                cs._short(commit), "%s address %r %s"
                % (role, commit["%s_email" % role], problem)))
    return found


def _identity_findings(commit):
    found = authorship_findings(commit)
    own = {commit["author_email"], commit["committer_email"]}
    text = commit["subject"] + "\n" + commit["body"]
    for address in sorted(set(cs.EMAIL_RE.findall(text)) - own):
        found.append(cs.finding(
            cs.CONTRIBUTIONS, "foreign_address_in_message", cs._short(commit),
            "message carries the address %r" % (address,)))
    for match in cs.ATTRIBUTION_RE.finditer(commit["body"]):
        found.append(cs.finding(
            cs.CONTRIBUTIONS, "attribution_trailer", cs._short(commit),
            "message carries the trailer %r" % (match.group(0).strip(),)))
    return found


def check(repo, fx, today=None):
    """Findings for every commit the branch gained after the pinned series."""
    block = fx["contributions"]
    tip = fx["range"]["head_ref"]
    head = block.get("head_ref") or "HEAD"
    commits = cs.read_series(repo, tip, head)  # an unreadable range raises
    found = []
    if not is_ancestor(repo, tip, head):
        found.append(cs.finding(
            cs.CONTRIBUTIONS, "series_not_in_history", "-",
            "%s does not contain the published series tip %s -- history was "
            "rewritten, or the branch needs a rebase" % (head, tip[:9])))
    today = today or datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    base_day, _ = cs._branch_point_day(fx, repo)
    for commit in commits:
        found.extend(_identity_findings(commit))
        found.extend(cs._commit_window_findings(commit, base_day, "", today))
        if len(commit["parents"]) > 2:
            found.append(cs.finding(
                cs.CONTRIBUTIONS, "octopus_merge", cs._short(commit),
                "commit has %d parents" % len(commit["parents"])))
    found.extend(cs.check_message(
        [c for c in commits if len(c["parents"]) < 2],
        {"subject_exemptions": block.get("subject_exemptions")}))
    return found
