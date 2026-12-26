"""PLAIN LINE ENDS from jq on Windows, where jq.exe writes CR LF unless it gets -b.

Runner:  python3 -m unittest tests.integration.test_windows_jq_line_ends -v

bash takes OSTYPE from the environment and jq is a stand-in, so every arm runs on
any host. An arm that must stay as it was shares a method with one that must not.
"""

import os
import unittest

try:
    from tests.integration.test_windows_python_lookup import (
        BASH, HOOKS, REAL, REPO_ROOT, _Case)
except ImportError:
    from test_windows_python_lookup import BASH, HOOKS, REAL, REPO_ROOT, _Case

LOOP = REPO_ROOT + "/scripts/loop"

# Answers every call with one word: log-tool.sh names its session folder after it.
_JQ = """#!/bin/sh
end='\\r\\n'
for arg in "$@"; do
  if [ "$arg" = -b ]; then %s; fi
done
printf "word$end"
"""
JQ = _JQ % "end='\\n'"
JQ_WITHOUT_B = _JQ % "echo 'Unknown arguments' >&2; exit 2"

# Shows what reached it: every argument, then its input.
JQ_ECHO = """#!/bin/sh
for arg in "$@"; do echo "<$arg>"; done
cat
"""

# (jq, OSTYPE, what one call must write)
ARMS = ((JQ, "msys", b"word\n"),
        (JQ, "cygwin", b"word\n"),
        (JQ, "linux-gnu", b"word\r\n"),
        (JQ_WITHOUT_B, "cygwin", b"word\r\n"))


class TestJqLineEnds(_Case):

    def setUp(self):
        super().setUp()
        self.tools = [os.path.dirname(BASH), "/usr/bin", "/bin"] \
            if os.name != "nt" else [os.path.dirname(BASH)]

    def assertWrites(self, name, argv, **env):
        """Run ``argv`` in every arm and read the one file ``name`` it leaves."""
        for num, (jq, ostype, want) in enumerate(ARMS):
            with self.subTest(ostype=ostype, has_b=jq is JQ):
                # A relative name: under linux-gnu, C:/ is not an absolute path.
                kdir = "kb%d" % num
                os.makedirs(os.path.join(self.tmp, kdir))
                proc = self.run_bash(
                    argv, [self.stubs("bin%d" % num, jq=jq)] + self.tools, ostype=ostype,
                    stdin="{}", AGENTWARE_KNOWLEDGE_DIR=kdir, **env)
                self.assertEqual((proc.returncode, proc.stdout), (0, ""), proc.stderr)
                files = {}
                for folder, _, names in os.walk(os.path.join(self.tmp, kdir)):
                    for each in names:
                        with open(os.path.join(folder, each), "rb") as fh:
                            files[each] = fh.read()
                self.assertEqual(files.get(name), want)
                if b"\r" not in want:
                    self.assertEqual([n for n in files if b"\r" in files[n]], [])

    def test_a_hook(self):
        self.assertWrites("live.jsonl", [HOOKS + "/log-tool.sh"])

    def test_the_loop(self):
        self.assertWrites("metrics.jsonl", ["-c", """
            . "$HOOKS/python.sh"
            KDIR="$AGENTWARE_KNOWLEDGE_DIR" FEATURE_NAME=f
            DOCS_DIR="$KDIR" STATE_DIR="$KDIR"
            open_markers() { echo 0; }
            . "$LOOP/metrics.sh"
            emit_metric main 1 1 0 0 pending complete 0 0
        """], HOOKS=HOOKS, LOOP=LOOP)

    def test_arguments_and_input_arrive_unchanged(self):
        script = """
            . "$HOOKS/python.sh"
            echo payload | jq -r 'a  b' '' '*'
        """
        for num, (ostype, flag) in enumerate((
                ("msys", "<-b>\n"), ("cygwin", "<-b>\n"), ("linux-gnu", ""))):
            with self.subTest(ostype=ostype):
                proc = self.run_bash(
                    ["-c", script], [self.stubs("echo%d" % num, jq=JQ_ECHO)] + self.tools,
                    ostype=ostype, HOOKS=HOOKS)
                self.assertEqual(proc.stdout, flag + "<-r>\n<a  b>\n<>\n<*>\npayload\n",
                                 proc.stderr)

    def test_the_function_exists_only_where_it_helps(self):
        """Without jq there is no function, so the checks for a missing jq still work."""
        # Nothing else on PATH: a host's own jq may sit beside coreutils.
        base = dict(python3=REAL, python=REAL,
                    dirname="#!/bin/sh\necho \"${1%/*}\"\n")
        script = """
            . "$HOOKS/common.sh"
            echo "$(type -t jq),$AW_HAVE_JQ,$(aw_json_field '{"a":"python"}' .a)"
            DRY_RUN=true
            . "$LOOP/preflight.sh"
        """
        for num, (jq, ostype, want) in enumerate((
                (JQ, "msys", "function,1,word"),
                (JQ, "cygwin", "function,1,word"),
                (JQ, "linux-gnu", "file,1,word"),
                (JQ_WITHOUT_B, "cygwin", "file,1,word"),
                (None, "cygwin", ",,python"),
                (None, "linux-gnu", ",,python"))):
            with self.subTest(ostype=ostype, want=want):
                stubs = dict(base, jq=jq) if jq else base
                proc = self.run_bash(["-c", script], [self.stubs("only%d" % num, **stubs)],
                                     ostype=ostype, HOOKS=HOOKS, LOOP=LOOP)
                first, _, rest = proc.stdout.partition("\n")
                self.assertEqual(first.replace("\r", ""), want, proc.stderr)
                self.assertEqual("required dependency 'jq' not found" in rest,
                                 jq is None, rest)
                # The next check speaks only when the one for jq let the run go on.
                self.assertEqual("plan file not found" in rest, jq is not None, rest)


if __name__ == "__main__":
    unittest.main()
