"""Several agents may change one plan or graph at the same time.

Separate processes, a temp knowledge base and a temp HOME: no edit that was
reported as saved may be missing, and one agent alone may win a claim.
"""

from tests._paths import TESTS_DIR

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

REPO = os.path.dirname(TESTS_DIR)
AGENTS = 4
EDITS = 4

PLAN = """# Plan — Demo

> Feature: `demo`
> Created: 2026-12-24
> Status: draft
> Type: feature work

---

## Context

Demo context.

---

## Target packages

- /code/app

---

## Tasks

- ⬜ **1** [e2e] End-to-end verification of the feature.
  *Verify:* true
- ⬜ **2** [kb] Knowledge-base update.
  Run `scripts/agentware audit --stale`, add a learning via `scripts/agentware learn`, then `scripts/agentware features`.
  *Verify:* `scripts/agentware index validate` exits 0; `scripts/agentware worklog scan` reports 0 unpromoted markers.

---

## Acceptance criteria

- [ ] It works.

---

## Operational

- **Max iterations:** 30
- **Self-extension:** NO

<promise>DEMO_COMPLETE</promise>
"""

# Prints how many of its commands reported success.
WORKER = """
import argparse, contextlib, io, sys, time
sys.path.insert(0, sys.argv[1])
role, agent, go = sys.argv[2], sys.argv[3], float(sys.argv[4])
import agentware_lib.features.graphdag.graphedit as graphedit
import agentware_lib.ops.planauthor.planedit as planedit
import agentware_lib.ops.planauthor.planstate as planstate
ok = 0
while time.time() < go:
    pass
sink = io.StringIO()
with contextlib.redirect_stdout(sink):
    for i in range(int(sys.argv[5])):
        if role == "add":
            rc = planedit.cmd_plan_add_task(argparse.Namespace(
                feature="demo", description="edit-%s-%d" % (agent, i),
                verify="true", e2e=False, kb=False, format="text"))
        elif role == "node":
            rc = graphedit.cmd_graph_add_node(argparse.Namespace(
                name="g", feature="demo%s%d" % (agent, i), checkpoint=None,
                format="text"))
        else:
            rc = planstate.cmd_plan_claim(argparse.Namespace(
                feature="demo", actor="loop", handle="agent" + agent,
                host="host" + agent, now=None, format="text"))
        ok += rc == 0
print(ok)
"""


class PlanWritersTakeTurnsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="aw_planturns_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.kdir = os.path.join(self.dir, "kb")
        os.makedirs(self.kdir)
        with open(os.path.join(self.kdir, "index.json"), "w") as f:
            json.dump({"entries": [], "tags": {}}, f)
        self.env = dict(os.environ, HOME=self.dir, USERPROFILE=self.dir,
                        AGENTWARE_KNOWLEDGE_DIR=self.kdir)

    def _plan(self, feature):
        path = os.path.join(self.kdir, "work", feature, "plan.md")
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(PLAN)
        return path

    def _race(self, role, edits):
        go = time.time() + 1.5
        workers = [subprocess.Popen(
            [sys.executable, "-c", WORKER, os.path.join(REPO, "scripts"), role,
             str(k), str(go), str(edits)], env=self.env, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE) for k in range(AGENTS)]
        done = [w.communicate(timeout=120) for w in workers]
        for worker, (_, err) in zip(workers, done):
            self.assertEqual(worker.returncode, 0, err)
        return sum(int(out) for out, _ in done)

    def test_every_task_added_at_once_is_kept(self):
        path = self._plan("demo")
        self.assertEqual(self._race("add", EDITS), AGENTS * EDITS)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read().count("edit-"), AGENTS * EDITS)

    def test_only_one_agent_claims_a_plan(self):
        self._plan("demo")
        self.assertEqual(self._race("claim", 1), 1)

    def test_every_node_added_to_a_graph_at_once_is_kept(self):
        for k in range(AGENTS):
            for i in range(EDITS):
                self._plan("demo%d%d" % (k, i))
        cli = os.path.join(REPO, "scripts", "agentware")
        subprocess.run([sys.executable, cli, "graph", "new", "g"],
                       env=self.env, check=True, stdout=subprocess.PIPE)
        self.assertEqual(self._race("node", EDITS), AGENTS * EDITS)
        with open(os.path.join(self.kdir, "work", "graphs", "g", "graph.json"),
                  encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)["nodes"]), AGENTS * EDITS)


if __name__ == "__main__":
    unittest.main()
