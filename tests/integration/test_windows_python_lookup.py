"""PYTHON LOOKUP on Windows — a PC where `python3` is missing or a placeholder.

Runner:  python3 -m unittest tests.integration.test_windows_python_lookup -v

bash takes OSTYPE from the environment, so every arm runs on any host: PATH holds
stub commands that either stand in for a real Python or fail the way Windows does.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

try:
    from tests.integration.test_resolver_parity import _clean_env
except ImportError:
    from test_resolver_parity import _clean_env

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))).replace("\\", "/")
HOOKS = REPO_ROOT + "/scripts/hooks"
CLI = REPO_ROOT + "/scripts/agentware"
BASH = shutil.which("bash")

REAL = '#!/bin/sh\nexec "%s" "$@"\n' % sys.executable.replace("\\", "/")
PLACEHOLDER = '#!/bin/sh\necho "Python was not found" >&2\nexit 49\n'
SHOW = "import sys; print(sys.stdin.read(), sys.argv[1:])"


class _Case(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aw_pylookup_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def stubs(self, sub="bin", **commands):
        """A PATH entry holding exactly these commands."""
        folder = os.path.join(self.tmp, sub)
        os.makedirs(folder)
        for name, body in commands.items():
            path = os.path.join(folder, name)
            with open(path, "w", newline="\n") as fh:
                fh.write(body)
            os.chmod(path, 0o755)
        return folder

    def run_bash(self, argv, path, ostype="cygwin", stdin="", **env):
        full = _clean_env(HOME=self.tmp, AGENTWARE_CONFIG_HOME=self.tmp,
                          OSTYPE=ostype, PATH=os.pathsep.join(path), **env)
        if "AW_PYTHON" not in env:
            full.pop("AW_PYTHON", None)
        return subprocess.run([BASH] + argv, input=stdin, env=full, cwd=self.tmp,
                              capture_output=True, encoding="utf-8")


class TestLookup(_Case):

    def assertRuns(self, path, **kw):
        proc = self.run_bash([HOOKS + "/python.sh", "-c", SHOW, "a b", "$x"],
                             path, stdin="payload", **kw)
        self.assertEqual((proc.returncode, proc.stdout.strip()),
                         (0, "payload ['a b', '$x']"), proc.stderr)

    def test_python_without_python3(self):
        path = [self.stubs(python=REAL)]
        for ostype in ("msys", "cygwin"):
            with self.subTest(ostype=ostype):
                self.assertRuns(path, ostype=ostype)

    def test_placeholder_is_skipped(self):
        self.assertRuns([self.stubs(python3=PLACEHOLDER, python=REAL)])

    def test_placeholder_does_not_hide_a_later_real_one(self):
        self.assertRuns([self.stubs("a", python3=PLACEHOLDER, python=PLACEHOLDER),
                         self.stubs("b", python=REAL)])

    def test_only_the_py_launcher(self):
        """`py` answers with the native, backslashed path of the real one."""
        real = os.path.join(self.stubs("installed", interpreter=REAL), "interpreter")
        self.assertRuns([self.stubs(
            python3=PLACEHOLDER, py="#!/bin/sh\nprintf '%%s' '%s'\n" % real)])

    def test_a_remembered_python_that_is_gone_is_looked_up_again(self):
        self.assertRuns([self.stubs(python=REAL)], AW_PYTHON="/gone/python")

    def test_none_works_says_how_to_fix_it(self):
        proc = self.run_bash([HOOKS + "/python.sh", "-c", SHOW],
                             [self.stubs(python3=PLACEHOLDER)])
        self.assertEqual((proc.returncode, proc.stdout), (127, ""))
        self.assertIn("winget install", proc.stderr)

    def test_posix_runs_python3_directly(self):
        """No probe, no fallback, and an inherited AW_PYTHON is not consulted."""
        path = [self.stubs(python3='#!/bin/sh\necho "ran $#"\n', python=REAL)]
        for argv in ([HOOKS + "/python.sh", "x"], [CLI]):
            with self.subTest(argv=argv):
                proc = self.run_bash(argv, path, ostype="linux-gnu",
                                     AW_PYTHON="/gone/python")
                self.assertEqual(proc.stdout.strip(), "ran %d" % (
                    1 if argv[0] == CLI else len(argv) - 1), proc.stderr)


class TestCallers(_Case):

    def setUp(self):
        super().setUp()
        self.kdir = os.path.join(self.tmp, "kb").replace("\\", "/")
        # A host's own python3 may sit beside coreutils; the stubs come first.
        self.tools = [os.path.dirname(BASH), "/usr/bin", "/bin"] \
            if os.name != "nt" else [os.path.dirname(BASH)]

    def session_start(self, path=(), **env):
        proc = self.run_bash([HOOKS + "/session-start.sh"], list(path) + self.tools,
                             stdin="{}", AGENTWARE_KNOWLEDGE_DIR=self.kdir, **env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        try:
            return json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
        except ValueError:
            return proc.stdout      # no jq: the hook prints plain text

    def test_the_cli_starts(self):
        proc = self.run_bash([CLI, "config", "--knowledge-dir-only"],
                             [self.stubs(python3=PLACEHOLDER, python=REAL)],
                             AGENTWARE_KNOWLEDGE_DIR=self.kdir)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(os.path.basename(proc.stdout.strip()), "kb")

    def test_the_documented_shortcuts_name_the_project(self):
        """The PLAN_AW / WORK_AW lines onboarding writes, run as a user would."""
        with open(REPO_ROOT + "/.claude/skills/onboarding/SKILL.md",
                  encoding="utf-8") as fh:
            lines = [ln.strip() for ln in fh if ln.strip().startswith("alias ")]
        self.assertEqual(len(lines), 4)
        project, plain = (os.path.join(self.tmp, d) for d in ("my app", "plain"))
        os.makedirs(os.path.join(project, ".git"))
        os.makedirs(plain)
        agent = "#!/bin/sh\necho started\n"
        path = [self.stubs(python3=PLACEHOLDER if os.name == "nt" else REAL,
                           python=REAL, claude=agent, codex=agent)] + self.tools
        for line in lines:
            name = line.split("=")[0].split()[1]
            script = "shopt -s expand_aliases\n%s\n%s\n" % (
                line.replace("$AW_REPO", REPO_ROOT), name)
            for where, want in ((project, "agentware: my app @ "),
                                (plain, "agentware: ")):
                with self.subTest(line=line[-60:], where=where):
                    proc = self.run_bash(
                        ["-c", 'cd "$WHERE" && eval "$SCRIPT"'], path,
                        ostype="cygwin" if os.name == "nt" else "linux-gnu",
                        WHERE=where.replace("\\", "/"), SCRIPT=script)
                    self.assertIn(want, proc.stdout, proc.stderr)
                    self.assertIn("started", proc.stdout)
                    self.assertEqual(where == project,
                                     "no project resolved" not in proc.stdout)

    def test_prompt_and_transcript_are_logged(self):
        os.makedirs(self.kdir)
        path = [self.stubs(python3=PLACEHOLDER, python=REAL)] + self.tools
        transcript = os.path.join(self.tmp, "t.jsonl").replace("\\", "/")
        with open(transcript, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "user", "message": {
                "role": "user", "content": "caf\u00e9 \u2713"}}) + "\n")
        for hook, payload in (
                ("log-prompt.sh", {"prompt": "caf\u00e9 \u2713"}),
                ("log-stop.sh", {"transcript_path": transcript})):
            proc = self.run_bash(
                [HOOKS + "/" + hook], path, AGENTWARE_KNOWLEDGE_DIR=self.kdir,
                stdin=json.dumps(dict(payload, session_id="s1", cwd="x")))
            self.assertEqual(proc.returncode, 0, proc.stderr)
        for rel in ("prompts.log", "sessions/s1/main.md"):
            with open(os.path.join(self.kdir, "logs", rel), encoding="utf-8") as fh:
                self.assertIn("caf\u00e9 \u2713", fh.read(), rel)

    def test_startup_warns_when_python_is_missing(self):
        out = self.session_start(AW_PYTHON_MISSING="1")
        self.assertIn("AGENTWARE_WARNING: agentware needs Python 3", out)

    def test_startup_warns_about_a_knowledge_dir_that_is_not_there(self):
        self.assertIn("'%s' does not exist" % self.kdir, self.session_start())
        self.assertFalse(os.path.exists(self.kdir), "the check must not create it")

    def test_startup_says_nothing_when_all_is_well(self):
        os.makedirs(self.kdir)
        out = self.session_start([self.stubs(python=REAL)])
        self.assertIn("AGENTWARE_STATUS", out)
        self.assertNotIn("AGENTWARE_WARNING", out)

    def test_the_loop_stops_before_it_starts(self):
        """The real script, which needs Python before it reaches preflight.sh."""
        proc = self.run_bash([REPO_ROOT + "/agentware.sh", "some-feature", "--dry-run"],
                             [self.stubs(jq=REAL)] + self.tools,
                             AW_PYTHON_MISSING="1", AGENTWARE_KNOWLEDGE_DIR=self.kdir)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("needs Python 3", proc.stdout)
        self.assertNotIn("run onboarding first", proc.stdout)


if __name__ == "__main__":
    unittest.main()
