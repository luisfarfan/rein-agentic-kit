"""Inside the driver, the same command is not run twice on the same tree.

When a task's Verification is exactly a command its gate just ran (the repo's test or an
affected-test step), on the same tree state and gate environment, the gate step's result is the
Verification's. Anything that weakens that binding is rejected, and the log says why.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import gate_cache  # noqa: E402
import ship  # noqa: E402
import ship_decide as sd  # noqa: E402
import ship_state as ss  # noqa: E402

ENV = {"APP_DB": "app_test_x"}


def report(outcome="ok", command="pnpm test", env=ENV, **extra):
    step = {"slot": "test", "command": command, "executedCommand": command, "outcome": outcome,
            "exitCode": 0 if outcome == "ok" else 1, "invocable": True, "outputHead": [],
            "errorLines": ["FAILED tests/test_x.py::test_y"] if outcome == "failed" else []}
    step.update(extra)
    rep = {"results": {"test": step}}
    if env is not None:
        rep["envDigest"] = gate_cache.env_digest(env)
    return json.dumps({"decision": {"decision": "green" if outcome == "ok" else "red"}, "report": rep})


class Binding(unittest.TestCase):
    def reuse(self, out, command="pnpm test", env=ENV, before="t1", after="t1"):
        return ship.gate_step_reuse(out, command, gate_cache.env_digest(env), before, after)

    def test_a_passing_identical_step_is_reused(self):
        result, why = self.reuse(report())
        self.assertEqual(result, (0, ""))
        self.assertIn("verification reused gate step test", why)

    def test_a_failing_identical_step_is_reused_as_a_failure(self):
        result, why = self.reuse(report("failed"))
        self.assertEqual(result[0], 1)
        self.assertIn("FAILED tests/test_x.py::test_y", result[1])

    def test_no_identical_step_is_not_a_rejection(self):
        self.assertEqual(self.reuse(report(command="pnpm test -- a.spec.ts")), (None, ""))
        self.assertEqual(self.reuse("not json"), (None, ""))

    def test_rejections_say_why(self):
        cases = {
            "different gate environment": dict(out=report(), env={"APP_DB": "other"}),
            "changed while the gate ran": dict(out=report(), after="t2"),
            "tree state is unknown": dict(out=report(), before=""),
            "cache hit": dict(out=report(cached=True)),
            "evidence reused by the execution engine": dict(out=report(reusedEvidence=True, evidenceKey="a" * 64)),
            "does not bind its environment": dict(out=report(env=None)),
            "did not complete": dict(out=report("not_invocable")),
        }
        for expected, kw in cases.items():
            with self.subTest(expected):
                result, why = self.reuse(**kw)
                self.assertIsNone(result)
                self.assertIn(expected, why)


class DriverRunsOnce(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.wt = os.path.join(self.tmp.name, "wt")
        os.makedirs(self.wt)
        for args in (("init", "-q"), ("config", "user.email", "t@e.x"), ("config", "user.name", "t")):
            subprocess.run(["git", "-C", self.wt, *args], check=True, capture_output=True)
        with open(os.path.join(self.wt, "a.py"), "w", encoding="utf-8") as fh:
            fh.write("x = 1\n")
        subprocess.run(["git", "-C", self.wt, "add", "a.py"], check=True, capture_output=True)
        subprocess.run(["git", "-C", self.wt, "commit", "-qm", "a"], check=True, capture_output=True)
        self.ran = []
        saved = ship.run_task_verification

        def verify(command, path, timeout, env=None, **kw):
            self.ran.append(command)
            return 0, ""
        ship.run_task_verification = verify
        self.addCleanup(setattr, ship, "run_task_verification", saved)
        saved_guard = ship._guard.run_guard
        ship._guard.run_guard = lambda *a, **k: ([], "")
        self.addCleanup(setattr, ship._guard, "run_guard", saved_guard)

    def driver(self, runner):
        drv = ship._Driver.__new__(ship._Driver)
        drv.state = ss.ShipState(change="c", plan_path="")
        drv.state.tasks["T1"] = ss.TaskState(id="T1", repo="api", deps=[], human_review=False,
                                             verification="`pnpm test`", type="implementation",
                                             status="gating", dispatch_id="d1")
        drv.state.worktree_paths = {"api": self.wt}
        drv.ctx, drv.cfg = {"repos": {"api": {"worktreeBaseRef": "origin/main"}}}, sd.ShipConfig()
        drv.say = lambda *a, **k: None
        drv.gate_runner = runner
        self.log = os.path.join(self.tmp.name, "gates.jsonl")
        drv.gate_log_path = lambda: self.log
        drv.root_protected = lambda: []
        drv.worktree_env = lambda repo, path: dict(ENV)
        return drv

    def test_the_verification_reuses_the_identical_gate_step(self):
        verdict = self.driver(lambda path, unit_only, timeout=900.0, **kw: (0, report())).run_gate(sd.RunGate("T1", True))
        self.assertEqual(verdict.exit_code, 0)
        self.assertEqual(self.ran, [], "the same command on the same tree ran once, in the gate")
        [entry] = ship._gate_log.read(self.log)
        self.assertIn("reused gate step test", entry["verificationReuse"])

    def test_a_tree_changed_by_the_gate_runs_the_verification(self):
        def runner(path, unit_only, timeout=900.0, **kw):
            with open(os.path.join(path, "generated.py"), "w", encoding="utf-8") as fh:
                fh.write("y = 2\n")
            return 0, report()
        verdict = self.driver(runner).run_gate(sd.RunGate("T1", True))
        self.assertEqual(verdict.exit_code, 0)
        self.assertEqual(self.ran, ["pnpm test"])
        [entry] = ship._gate_log.read(self.log)
        self.assertIn("not reused: the worktree changed while the gate ran", entry["verificationReuse"])

    def test_a_different_env_runs_the_verification(self):
        out = report(env={"APP_DB": "someone_else"})
        self.driver(lambda path, unit_only, timeout=900.0, **kw: (0, out)).run_gate(sd.RunGate("T1", True))
        self.assertEqual(self.ran, ["pnpm test"])
        [entry] = ship._gate_log.read(self.log)
        self.assertIn("different gate environment", entry["verificationReuse"])


if __name__ == "__main__":
    unittest.main()
