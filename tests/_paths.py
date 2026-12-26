"""The ONE anchor a LAYERED test file uses to find the corpus and the repo.

Task 58 layered the corpus: a test file now sits at `tests/unit/<layer>/`,
`tests/integration/`, `tests/e2e/` or `tests/gates/` rather than flat under
`tests/`. That makes the idiom every flat file used --

    REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

-- depth-dependent, and depth-dependence is the failure mode that does NOT
announce itself: the chain still resolves, just to the wrong directory, so the
test reads an empty tree and passes vacuously instead of erroring.

So the anchor is computed ONCE, here, relative to this file -- which sits at
the corpus root and never moves -- and every layered test imports it:

    from tests._paths import REPO_ROOT, TESTS_DIR

No fallback import is offered on purpose. Discovery runs with the repo root as
`top_level_dir`, and a standalone run is `python3 -m unittest
tests.unit.ops.test_x` from the repo root, so `tests` is importable in both.
An `except ImportError: from _paths import ...` fallback would only fire with
the repo root missing from `sys.path` -- exactly the state in which a
silently-wrong root is most likely.
"""

import os
import shutil
import tempfile

#: `<repo>/tests` -- the corpus root, and the directory holding the gate
#: helper modules (`_fixtures`, `_portability_gate`, ...) that layered tests
#: put on `sys.path` before importing by bare name.
TESTS_DIR = os.path.dirname(os.path.realpath(__file__))

#: `<repo>` -- the package checkout root.
REPO_ROOT = os.path.dirname(TESTS_DIR)


def _can_symlink():
    """Windows allows it only for administrators or in Developer Mode."""
    folder = tempfile.mkdtemp(prefix="aw_symlink_probe_")
    try:
        os.symlink("target", os.path.join(folder, "link"))
        return True
    except (OSError, NotImplementedError):
        return False
    finally:
        shutil.rmtree(folder, ignore_errors=True)


CAN_SYMLINK = _can_symlink()

#: chmod(path, 0) makes a file unreadable: not for root, and never on Windows.
CAN_DENY_READ = os.name != "nt" and os.geteuid() != 0


def link_or_copy_tree(src, dst):
    """Make the folder `src` available at `dst`, copying where links are refused."""
    if CAN_SYMLINK:
        os.symlink(src, dst)
    else:
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__"))


#: Windows files have no owner/group/other permission bits to set or lose.
HAS_MODE_BITS = os.name != "nt"
