"""Text in and out of the real CLI and hooks is UTF-8, and files are written with LF.

On Windows a piped stream defaults to the ANSI code page and a text-mode file to
CRLF. The first crashed `recall` on any summary holding a symbol, saved piped text
garbled and left rendered transcripts empty; the second made `relate` refuse every
entry the toolkit had itself written there.

The CLI runs as a subprocess, because the defaults only differ on a real pipe.
Hermetic: a temp knowledge dir and HOME.
"""

from tests._paths import TESTS_DIR

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(TESTS_DIR)
SCRIPTS = os.path.join(REPO, "scripts")
TEXT = "caf\u00e9 \u2192 \u2705"


class TextIsUtf8AndLfTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="aw_text_")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.kdir = os.path.join(self.home, "kb")
        os.makedirs(os.path.join(self.kdir, "learnings"))
        with open(os.path.join(self.kdir, "index.json"), "w") as f:
            json.dump({"entries": [], "tags": {}}, f)
        self.env = dict(os.environ, HOME=self.home, USERPROFILE=self.home,
                        AGENTWARE_KNOWLEDGE_DIR=self.kdir)
        # The point is the default: neither may rescue or break it.
        for name in ("PYTHONUTF8", "PYTHONIOENCODING"):
            self.env.pop(name, None)

    def _cli(self, *args, **kwargs):
        proc = subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "agentware")] + list(args),
            input=kwargs.get("stdin", "").encode("utf-8"), env=self.env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        return proc.stdout.decode("utf-8")

    def _learn(self, topic):
        self._cli("learn", "--topic", topic, "--summary", "summary " + TEXT,
                  "--tags", "t", "--content", "-", stdin="body " + TEXT + "\n")
        with open(os.path.join(self.kdir, "learnings", topic + ".md"), "rb") as f:
            return f.read()

    def test_piped_text_is_saved_as_typed_with_lf(self):
        raw = self._learn("one")
        self.assertIn(("body " + TEXT).encode("utf-8"), raw)
        self.assertNotIn(b"\r", raw)

    def test_a_symbol_in_a_result_does_not_crash_search(self):
        self._learn("one")
        self.assertIn(TEXT, self._cli("recall", "summary"))
        self.assertIn(TEXT, self._cli("query", "--id", "learn-one"))

    @unittest.skipUnless(shutil.which("bash"), "the loop needs bash")
    def test_the_loop_finds_every_target_folder_of_a_plan(self):
        """bash reads the list line by line: a CR would stay on all but the last."""
        targets = [os.path.join(self.home, name) for name in ("one", "two", "three")]
        for target in targets:
            os.mkdir(target)
        with open(os.path.join(self.home, "plan.md"), "w", encoding="utf-8") as f:
            f.write("# Plan\n\n## Target packages\n\n%s\n"
                    % "\n".join("- %s" % t for t in targets))
        self.assertEqual(self._cli("plan", "target-dirs", "--path", f.name),
                         "".join(t + "\n" for t in targets))
        # Only the target gate is under test, so lint is stubbed to pass.
        gate = ('cd "$1" || exit 9; log() { :; }; source scripts/loop/gates-plan.sh\n'
                'real="$PWD/scripts/agentware"\n'
                'scripts/agentware() { [ "$2" = lint ] || "$real" "$@"; }\n'
                'DOCS_DIR="$2"; run_plan_gates')
        proc = subprocess.run(
            [shutil.which("bash"), "-c", gate, "gate", os.path.dirname(SCRIPTS),
             self.home], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=dict(self.env, AGENTWARE_DISABLE_PREMISE_GATE="1"))
        out = proc.stdout.decode("utf-8", "replace")
        self.assertNotIn("existence gate FAILED", out)
        self.assertEqual(proc.returncode, 0, out)

    def test_an_entry_the_toolkit_wrote_can_be_linked(self):
        self._learn("one")
        self._learn("two")
        self._cli("relate", "learn-one", "--relates-to", "learn-two")

    @unittest.skipUnless(shutil.which("bash"), "the hooks need bash")
    def test_a_transcript_with_a_symbol_is_rendered(self):
        source = os.path.join(self.home, "main.jsonl")
        with open(source, "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "message": {
                "role": "user", "content": TEXT}}, ensure_ascii=False) + "\n")
        proc = subprocess.run(
            ["bash", "-c", '. scripts/hooks/common.sh && "$0" '
             "scripts/hooks/render-transcript.py \"$1\"", sys.executable, source],
            cwd=REPO, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertIn(TEXT, proc.stdout.decode("utf-8"),
                      proc.stderr.decode("utf-8", "replace"))

    def test_every_text_file_is_written_with_an_explicit_newline(self):
        missing = []
        for folder, _, names in os.walk(SCRIPTS):
            for name in sorted(n for n in names if n.endswith(".py")):
                path = os.path.join(folder, name)
                with open(path, encoding="utf-8") as f:
                    tree = ast.parse(f.read())
                missing += ["%s:%d" % (os.path.relpath(path, REPO), call.lineno)
                            for call in ast.walk(tree) if self._writes_text(call)]
        self.assertEqual(missing, [], 'pass newline="\\n", or Windows writes CRLF')

    @staticmethod
    def _writes_text(node):
        """An open()/fdopen() for "w", "a" or "x" that names an encoding, no newline.

        Lock files and os.devnull are opened without an encoding: no text is kept.
        """
        if not isinstance(node, ast.Call) or len(node.args) < 2:
            return False
        name = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
        mode = getattr(node.args[1], "value", None)
        given = {k.arg for k in node.keywords}
        return (name in ("open", "fdopen") and mode in ("w", "a", "x")
                and "encoding" in given and "newline" not in given
                and "devnull" not in ast.dump(node.args[0]))


if __name__ == "__main__":
    unittest.main()
