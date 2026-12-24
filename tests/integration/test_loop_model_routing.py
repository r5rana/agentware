"""Tests for per-task model routing and stall escalation (issue #3).

Sources the real bash libraries (`args.sh`, `routing.sh`, `markers.sh`,
`spawn.sh`, `safety.sh`) against synthetic throwaway plans and stubbed
`scripts/agentware` / `git` binaries on PATH. Also verifies that `[model: ...]`
task annotations lint clean under `plan lint --strict`.

Runner: python3 -m unittest tests.integration.test_loop_model_routing -v
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests._paths import REPO_ROOT
from tests.unit.ops._plan_lint_support import GOOD_PLAN, _raw_run_cli

LOOP_DIR = os.path.join(REPO_ROOT, "scripts", "loop")


def _find_bash():
    if os.name == "nt":
        git_bash = r"C:\Program Files\Git\bin\bash.exe"
        if os.path.isfile(git_bash):
            return git_bash
    return shutil.which("bash")


BASH = _find_bash()


def _to_bash_path(path):
    if os.name != "nt":
        return path
    return path.replace("\\", "/")


@unittest.skipUnless(BASH, "bash is required to test scripts/loop/*.sh")
class LoopModelRoutingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aw-model-route-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.kdir = os.path.join(self.tmp, "kb")
        self.docs = os.path.join(self.kdir, "work", "261225-test-feat")
        os.makedirs(self.docs)
        self.plan = os.path.join(self.docs, "plan.md")
        self.bin_dir = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin_dir)
        stub = os.path.join(self.bin_dir, "python3")
        py_exec = _to_bash_path(sys.executable)
        with open(stub, "w", encoding="utf-8", newline="\n") as f:
            f.write('#!/usr/bin/env bash\nexec "%s" "$@"\n' % py_exec)
        os.chmod(stub, 0o755)

    def _write_plan(self, body):
        with open(self.plan, "w", encoding="utf-8", newline="\n") as f:
            f.write(body)

    def _run_bash(self, body):
        env = dict(os.environ)
        env["PATH"] = _to_bash_path(self.bin_dir) + os.pathsep + env.get("PATH", "")
        env["AGENTWARE_KNOWLEDGE_DIR"] = _to_bash_path(self.kdir)
        env["DOCS_DIR"] = _to_bash_path(self.docs)
        env["LOOP_LIB_DIR"] = _to_bash_path(LOOP_DIR)
        env["REPO_ROOT"] = _to_bash_path(REPO_ROOT)
        script = "set -e\ncd \"$REPO_ROOT\"\n" + body
        proc = subprocess.run(
            [BASH, "-c", script],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return proc.returncode, proc.stdout

    def test_current_task_model_reads_first_open_task_only(self):
        self._write_plan(
            "# Plan\n\n## Tasks\n\n"
            "- ✅ **1** [model: opus] Already done.\n"
            "  *Verify:* ok.\n"
            "- ⬜ **2** [model: haiku] Simple change.\n"
            "  *Verify:* ok.\n"
            "- ⬜ **3** [model: sonnet] Next change.\n"
            "  *Verify:* ok.\n"
        )
        rc, out = self._run_bash(
            'source "$LOOP_LIB_DIR/markers.sh"\n'
            'echo "id=$(current_task_id)"\n'
            'echo "model=$(current_task_model)"\n'
        )
        self.assertEqual(rc, 0, out)
        self.assertIn("id=2", out)
        self.assertIn("model=haiku", out)

    def test_current_task_model_handles_case_and_untagged_tasks(self):
        self._write_plan(
            "# Plan\n\n## Tasks\n\n"
            "- 🟡 **2.1** [Model: gpt-oss-20b] Local task.\n"
            "  *Verify:* ok.\n"
        )
        rc, out = self._run_bash(
            'source "$LOOP_LIB_DIR/markers.sh"\n'
            'echo "id=$(current_task_id)"\n'
            'echo "model=$(current_task_model)"\n'
        )
        self.assertEqual(rc, 0, out)
        self.assertIn("id=2.1", out)
        self.assertIn("model=gpt-oss-20b", out)

        self._write_plan(
            "# Plan\n\n## Tasks\n\n"
            "- ⬜ **1** Plain untagged task.\n"
            "  *Verify:* ok.\n"
        )
        rc, out = self._run_bash(
            'source "$LOOP_LIB_DIR/markers.sh"\n'
            'echo "id=$(current_task_id)"\n'
            'echo "model=$(current_task_model)"\n'
        )
        self.assertEqual(rc, 0, out)
        self.assertIn("id=1", out)
        self.assertIn("model=\n", out)

    def test_cli_flags_override_phase_models_and_validate_escalate_after(self):
        rc, out = self._run_bash(
            'source "$LOOP_LIB_DIR/common.sh"\n'
            'source "$LOOP_LIB_DIR/usage.sh"\n'
            'set -- 261225-test-feat --pre-model opus --main-model haiku '
            '--post-model sonnet --fallback-model opus --escalate-after 2\n'
            'source "$LOOP_LIB_DIR/args.sh"\n'
            'source "$LOOP_LIB_DIR/routing.sh"\n'
            'echo "pre=$PRE_MODEL main=$MAIN_MODEL post=$POST_MODEL fb=$FALLBACK_MODEL esc=$ESCALATE_AFTER"\n'
        )
        self.assertEqual(rc, 0, out)
        self.assertIn("pre=opus main=haiku post=sonnet fb=opus esc=2", out)

        rc, out = self._run_bash(
            'source "$LOOP_LIB_DIR/common.sh"\n'
            'source "$LOOP_LIB_DIR/usage.sh"\n'
            'set -- 261225-test-feat --escalate-after 0\n'
            'source "$LOOP_LIB_DIR/args.sh"\n'
        )
        self.assertNotEqual(rc, 0)
        self.assertIn("--escalate-after must be a positive integer", out)

    def test_resolve_role_axes_uses_active_main_model_override(self):
        rc, out = self._run_bash(
            'CLI=claude; MODEL=""; PRE_CLI=claude; PRE_MODEL=opus; PRE_LOCAL=""\n'
            'MAIN_CLI=claude; MAIN_MODEL=sonnet; MAIN_LOCAL=""\n'
            'POST_CLI=claude; POST_MODEL=opus; POST_LOCAL=""\n'
            'source "$LOOP_LIB_DIR/spawn.sh"\n'
            'ACTIVE_MAIN_MODEL=""\n'
            'local_check() {\n'
            '  local R_CLI R_MODEL R_LOCAL; resolve_role_axes "$1"\n'
            '  echo "$1:$R_CLI:$R_MODEL"\n'
            '}\n'
            'local_check main\n'
            'ACTIVE_MAIN_MODEL="haiku"\n'
            'local_check main\n'
            'local_check cloud\n'
        )
        self.assertEqual(rc, 0, out)
        self.assertIn("main:claude:sonnet", out)
        self.assertIn("main:claude:haiku", out)
        self.assertIn("cloud:claude:\n", out)

    def test_check_no_progress_escalates_once_then_aborts_on_continued_stalls(self):
        rc, out = self._run_bash(
            'source "$LOOP_LIB_DIR/common.sh"\n'
            'source "$LOOP_LIB_DIR/safety.sh"\n'
            'LIVE_LOG="' + _to_bash_path(os.path.join(self.tmp, "live.log")) + '"\n'
            'MAIN_CLI=claude; MAIN_MODEL=haiku; ACTIVE_MAIN_MODEL=haiku\n'
            'FALLBACK_MODEL=opus; ESCALATE_AFTER=2; NOPROGRESS_LIMIT=2\n'
            'active_task_id=1; task_escalated=false; noprogress_streak=0\n'
            'progress_signature() { echo "unchanged"; }\n'
            'check_no_progress 1 "unchanged"\n'
            'echo "iter1:streak=$noprogress_streak:model=$ACTIVE_MAIN_MODEL:esc=$task_escalated"\n'
            'check_no_progress 2 "unchanged"\n'
            'echo "iter2:streak=$noprogress_streak:model=$ACTIVE_MAIN_MODEL:esc=$task_escalated"\n'
            'check_no_progress 3 "unchanged"\n'
            'echo "iter3:streak=$noprogress_streak:model=$ACTIVE_MAIN_MODEL:esc=$task_escalated"\n'
            'check_no_progress 4 "unchanged"\n'
        )
        self.assertNotEqual(rc, 0)
        self.assertIn("iter1:streak=1:model=haiku:esc=false", out)
        self.assertIn("escalating to fallback model 'opus'", out)
        self.assertIn("iter2:streak=0:model=opus:esc=true", out)
        self.assertIn("iter3:streak=1:model=opus:esc=true", out)
        self.assertIn("AW_NOPROGRESS_ABORT", out)

    def test_dryrun_prints_fallback_and_first_open_task_model(self):
        self._write_plan(
            "# Plan\n\n## Tasks\n\n"
            "- ⬜ **1** [model: haiku] Cheap task.\n"
            "  *Verify:* ok.\n"
        )
        rc, out = self._run_bash(
            'source "$LOOP_LIB_DIR/common.sh"\n'
            'source "$LOOP_LIB_DIR/usage.sh"\n'
            'set -- 261225-test-feat --main-model sonnet --fallback-model opus --escalate-after 2 --dry-run\n'
            'source "$LOOP_LIB_DIR/args.sh"\n'
            'source "$LOOP_LIB_DIR/routing.sh"\n'
            'INITIALIZED=false; STATE_DIR="$DOCS_DIR/.loop"; FEATURE_UPPER="TEST"\n'
            'PRE_PROMPT="pre"; MAIN_PROMPT="main"; POST_PROMPT="post"\n'
            'source "$LOOP_LIB_DIR/markers.sh"\n'
            'source "$LOOP_LIB_DIR/spawn.sh"\n'
            'source "$LOOP_LIB_DIR/dryrun.sh"\n'
        )
        self.assertEqual(rc, 0, out)
        self.assertIn("Runtime (main):  claude model=sonnet", out)
        self.assertIn("Fallback model:  opus (escalate after 2 stall(s))", out)
        self.assertIn("Next task model: haiku (from plan.md)", out)
        self.assertIn("--model haiku", out)


class PlanLintModelAnnotationTest(unittest.TestCase):
    def test_plan_with_per_task_model_tags_lints_clean_strict(self):
        tmp = tempfile.mkdtemp(prefix="aw-plan-model-lint-")
        self.addCleanup(shutil.rmtree, tmp, True)
        tagged = GOOD_PLAN.replace(
            "- ⬜ **1**", "- ⬜ **1** [model: haiku]"
        ).replace(
            "- ⬜ **2**", "- ⬜ **2** [model: opus]"
        )
        plan_path = os.path.join(tmp, "plan.md")
        with open(plan_path, "w", encoding="utf-8") as f:
            f.write(tagged)
        code, out, err = _raw_run_cli(
            ["plan", "lint", "--path", plan_path, "--strict"], tmp
        )
        self.assertEqual(code, 0, out + err)


if __name__ == "__main__":
    unittest.main()
