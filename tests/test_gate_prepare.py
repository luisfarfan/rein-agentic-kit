"""I7: `gate.prepare` -- what must exist before a worktree's checks can run.

A storefront quick task failed its first `rein quick done`: typecheck needed the generated
`src/lib/proxima/generated`, which the worktree's setup never produced (`pnpm gen:api`).
`gate.prepare` is the project's own command: Rein runs it in the worktree before the first
slot of a gate that will actually run something. Its failure is a setup problem (126), never a red verdict on the code."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

from test_gate_run import GateRunCase  # noqa: E402
from test_quick_driver import CONFIG, DoneCase, _Gate  # noqa: E402

NEEDS_GEN = {"lint": "true", "typecheck": "test -f gen/api.ts", "test": "echo 1 passed in 0.01s"}


class Gate(GateRunCase):
    def test_typecheck_that_needs_generated_code_passes_once_prepare_generates_it(self):
        self.config(NEEDS_GEN, gate={"prepare": "mkdir -p gen && touch gen/api.ts"})
        code, payload = self.gate()
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["report"]["results"]["prepare"]["outcome"], "ok")

    def test_without_prepare_it_fails(self):
        self.config(NEEDS_GEN)
        code, _ = self.gate()
        self.assertEqual(code, 1)

    def test_a_failing_prepare_is_setup_not_red(self):
        self.config(NEEDS_GEN, gate={"prepare": "echo cannot reach the schema >&2; exit 4"})
        code, payload = self.gate()
        self.assertEqual(code, 126, payload)
        self.assertIn("prepare", json.dumps(payload["decision"]))
        self.assertEqual(payload["report"]["results"]["typecheck"]["outcome"], "not_invocable")

    def test_prepare_fills_the_worktree_placeholder(self):
        self.config({"lint": "test -f marker_proj", "test": "echo 1 passed in 0.01s"}, gate={"prepare": "touch marker_{worktree}"})
        code, payload = self.gate()
        self.assertEqual(code, 0, payload)


class QuickDone(DoneCase):
    def test_quick_done_prepares_before_its_light_gate(self):
        self.make_repo(config=dict(CONFIG, gate={"prepare": "pnpm gen:api"}))
        self.write("src/foo.ts", "v2\n")
        run = _Gate()
        code, run, _ = self.done(run=run)
        self.assertEqual(code, 0, self.text())
        self.assertEqual(run.slots()[0], "prepare")
        self.assertEqual(run.calls[0][1], "pnpm gen:api")


if __name__ == "__main__":
    unittest.main()


import gate_cache  # noqa: E402
import gate_run  # noqa: E402


class PrepareAndTree(GateRunCase):
    """A report names the tree the slots really checked -- the one after prepare."""

    def git(self, *args):
        subprocess.run(["git", "-C", self.root, "-c", "user.name=t", "-c", "user.email=t@t", *args],
                       check=True, capture_output=True)

    def committed(self):
        with open(os.path.join(self.root, "generated.txt"), "w") as fh:
            fh.write("bad\n")
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")

    def test_the_report_names_the_prepared_tree_not_the_unprepared_one(self):
        self.committed()
        unprepared = gate_cache.tree_state(self.root)
        steps = [("typecheck", "grep -qx good generated.txt", "grep -qx good generated.txt")]
        report = gate_run.run_steps(self.root, steps, lambda s, c: 60, prepare="echo good > generated.txt")
        self.assertEqual(report["results"]["typecheck"]["outcome"], "ok")
        self.assertEqual(report["treeState"], gate_cache.tree_state(self.root))
        self.assertNotEqual(report["treeState"], unprepared, "the pass is for the prepared tree")

    def test_prepare_runs_before_every_slot_of_that_gate(self):
        self.committed()
        lint = ("lint", "true", "true")
        steps = [lint, ("typecheck", "grep -qx good generated.txt", "grep -qx good generated.txt")]
        report = gate_run.run_steps(self.root, steps, lambda s, c: 60, prepare="echo good > generated.txt")
        self.assertEqual(list(report["results"])[0], "prepare")
        self.assertEqual(report["results"]["lint"]["outcome"], "ok")
