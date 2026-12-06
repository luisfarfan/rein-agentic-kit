"""A task's gate scope comes from its criterion, not from its type alone.

`Type: verification` used to run the default gate (every slot: build, testIntegration) and never
its own Verification. Now: its Verification plus the task tier, render demand kept; the full gate
only on `Gate: full`; a candidate-level Verification (the repo's full verify, suite or build) is
deferred to one run per repo and the task tier judges the task.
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

import plan  # noqa: E402
import plan_check  # noqa: E402
import ship  # noqa: E402
import ship_state as ss  # noqa: E402

REIN = os.path.join(os.path.dirname(HERE), "plugins", "rein", "bin", "rein")


def task(type_="implementation", verification="`pnpm test`", gate=""):
    return ss.TaskState(id="T1", repo="api", deps=[], human_review=False, verification=verification,
                        type=type_, gate=gate)


class Scope(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_an_implementation_task_runs_the_task_tier(self):
        self.assertEqual(ship.gate_scope(task(), "", "abc"), ({"tier": "task", "base": "abc"}, ""))

    def test_a_verification_task_runs_the_task_tier_with_the_render_demand(self):
        options, why = ship.gate_scope(task("verification"), "", "abc")
        self.assertEqual(options, {"tier": "task", "base": "abc", "keep_policy": True})
        self.assertIn("verification task", why)

    def test_gate_full_runs_every_slot(self):
        self.assertEqual(ship.gate_scope(task("verification", gate="full"), "", "abc")[0], {})
        self.assertEqual(ship.gate_scope(task(gate="Full"), "", "abc"), ({"tier": "full"}, "Gate: full in the plan"))

    def test_an_unknown_gate_value_never_runs_less(self):
        options, why = ship.gate_scope(task(gate="complete"), "", "abc")
        self.assertEqual(options, {"tier": "full"})
        self.assertIn("unrecognised", why)

    def config(self, **cfg):
        with open(os.path.join(self.tmp.name, "flow.config.json"), "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)

    def test_the_repo_full_verify_is_deferred_and_the_task_tier_judges_the_task(self):
        self.config(gate={"fullVerify": ["mise run verify"]})
        options, why = ship.gate_scope(task("verification", "`mise run  verify`"), self.tmp.name, "abc")
        self.assertEqual(options, {"tier": "task", "base": "abc", "keep_policy": True})
        self.assertIn("candidate-level", why)
        options, _ = ship.gate_scope(task("verification", "`mise run test:one x`"), self.tmp.name, "abc")
        self.assertEqual(options["tier"], "task")

    def test_the_suite_and_the_build_are_candidate_level_too(self):
        self.config(commands={"test": "mise run test", "build": "pnpm build"})
        for field in ("`mise run test`", "`pnpm build`", "`mise run test && pnpm build`"):
            with self.subTest(field):
                options, why = ship.gate_scope(task("verification", field), self.tmp.name, "abc")
                self.assertEqual(options, {"tier": "task", "base": "abc", "keep_policy": True})
                self.assertIn("candidate-level", why)

    def test_gate_full_in_the_plan_still_forces_the_full_tier(self):
        self.config(gate={"fullVerify": ["mise run verify"]})
        options, why = ship.gate_scope(task("verification", "`mise run verify`", gate="full"), self.tmp.name, "abc")
        self.assertEqual(options, {})
        self.assertIn("Gate: full", why)


class VerificationThatDoesNotRun(unittest.TestCase):
    """A verification task must never pass on "nothing to check at task level" alone."""

    def test_a_prose_verification_gets_the_full_gate(self):
        for field in ("open the page and look at it", "", "`curl https://x`"):
            with self.subTest(field=field):
                options, why = ship.gate_scope(task("verification", field), "", "abc")
                self.assertEqual(options, {}, "the full, render-aware gate (the previous behavior)")
                self.assertIn("will not run", why)

    def test_a_verification_that_cannot_be_invoked_falls_back_to_the_full_gate(self):
        import ship_decide as sd
        calls = []

        def runner(path, timeout=900.0, **kw):
            calls.append(kw.get("tier", ""))
            return 0, json.dumps({"decision": {"decision": "green", "reason": "nothing to check at task level"},
                                  "report": {"results": {}}})
        saved = ship.run_task_verification
        ship.run_task_verification = lambda *a, **k: (126, "shell exit 127: command not found")
        self.addCleanup(setattr, ship, "run_task_verification", saved)
        saved_guard = ship._guard.run_guard
        ship._guard.run_guard = lambda *a, **k: ([], "")
        self.addCleanup(setattr, ship._guard, "run_guard", saved_guard)
        with tempfile.TemporaryDirectory() as wt:
            drv = ship._Driver.__new__(ship._Driver)
            drv.state = ss.ShipState(change="c", plan_path="")
            drv.state.tasks["T1"] = ss.TaskState(id="T1", repo="api", deps=[], human_review=False,
                                                 verification="`pnpm e2e:health`", type="verification",
                                                 status="gating", dispatch_id="d1")
            drv.state.worktree_paths = {"api": wt}
            drv.ctx, drv.cfg, drv.gate_runner = {"repos": {"api": {"worktreeBaseRef": "origin/main"}}}, sd.ShipConfig(), runner
            said = []
            drv.say = said.append
            drv.gate_log_path = lambda: ""
            drv.root_protected = lambda: []
            drv.worktree_env = lambda repo, path: {}
            verdict = drv.run_gate(sd.RunGate("T1"))
        self.assertEqual(calls, ["task", ""], "the task tier, then the full gate in its place")
        self.assertEqual(verdict.exit_code, 0)
        self.assertTrue(any("the full gate runs instead" in line for line in said))

    def test_a_full_fallback_without_capacity_is_a_setup_verdict(self):
        import ship_decide as sd
        queued = json.dumps({"decision": {"decision": "setup"}, "report": {"results": {"test": {
            "slot": "test", "outcome": "not_invocable", "exitCode": 75, "invocable": False, "command": "pnpm test",
            "executionState": "queue_timeout", "queueMs": 90000, "runMs": 0}}}})
        calls = []

        def runner(path, timeout=900.0, **kw):
            calls.append(kw.get("tier", ""))
            return (0, "{}") if kw.get("tier") else (126, queued)
        saved = ship.run_task_verification
        ship.run_task_verification = lambda *a, **k: (126, "shell exit 127: command not found")
        self.addCleanup(setattr, ship, "run_task_verification", saved)
        with tempfile.TemporaryDirectory() as wt:
            drv = ship._Driver.__new__(ship._Driver)
            drv.state = ss.ShipState(change="c", plan_path="")
            drv.state.tasks["T1"] = ss.TaskState(id="T1", repo="api", deps=[], human_review=False,
                                                 verification="`pnpm e2e:health`", type="verification",
                                                 status="gating", dispatch_id="d1")
            drv.state.worktree_paths = {"api": wt}
            drv.ctx, drv.cfg, drv.gate_runner = {"repos": {"api": {"worktreeBaseRef": "origin/main"}}}, sd.ShipConfig(), runner
            drv.say = lambda *a: None
            drv.gate_log_path = lambda: ""
            drv.root_protected = lambda: []
            drv.worktree_env = lambda repo, path: {}
            verdict = drv.run_gate(sd.RunGate("T1"))
        self.assertEqual(calls, ["task", ""])
        self.assertEqual(verdict.exit_code, 126, "a queue timeout is not judged: the owner decides")

    def test_keep_policy_never_passes_on_an_empty_task_tier(self):
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "flow.config.json"), "w", encoding="utf-8") as fh:
                json.dump({"stack": "python", "commands": {"test": "echo ok", "testOne": "echo {target}"},
                           "verify": {"mode": "unit"}}, fh)
            env = dict(os.environ, REIN_CACHE_DIR=os.path.join(root, ".cache"),
                       REIN_GATE_LOG_DIR=os.path.join(root, ".log"))
            for args in (("init", "-q"), ("add", "flow.config.json"),
                         ("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "base")):
                subprocess.run(["git", "-C", root, *args], check=True, capture_output=True)
            with open(os.path.join(root, "README.md"), "w", encoding="utf-8") as fh:
                fh.write("prose: the change reaches no test, and the repo has no lint\n")

            def gate(*flags):
                return subprocess.run([sys.executable, REIN, "gate", root, "--json", "--tier", "task",
                                       "--base", "HEAD", *flags], capture_output=True, text=True, env=env).returncode
            self.assertEqual(gate(), 0, "an implementation task: nothing to check at task level")
            self.assertEqual(gate("--keep-policy"), 126, "a verification task: nothing proven is not green")
            # C9: with no command to select with, nothing to run is 126, never a pass.
            self.assertEqual(gate("--only", "lint"), 126)


class PlanField(unittest.TestCase):
    TEXT = ("- [ ] T001 Check it\n  - Type: verification\n  - Gate: full\n  - Verification: `x`\n"
            "- [ ] T002 Other\n  - Gate: everything\n  - Verification: `y`\n")

    def test_it_is_parsed_and_carried_into_the_ship_state(self):
        tasks = plan.parse_tasks_md(self.TEXT)
        self.assertEqual(tasks[0]["gate"], "full")
        state = ss.from_plan({"tasks": tasks}, "api")
        self.assertEqual(state.tasks["T001"].gate, "full")

    def test_a_plan_without_it_keeps_its_shape(self):
        self.assertNotIn("gate", plan.parse_tasks_md("- [ ] T001 a\n  - Verification: `x`\n")[0])

    def test_plan_check_flags_an_unknown_value(self):
        found = [f for f in plan_check.mechanical_findings(self.TEXT) if f.get("classId") == "plan field"]
        self.assertEqual([f["taskId"] for f in found], ["T002"])
        self.assertEqual(found[0]["severity"], "IMPORTANT")


class RenderDemandKept(unittest.TestCase):
    def test_keep_policy_keeps_the_render_demand_on_the_task_tier(self):
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "flow.config.json"), "w", encoding="utf-8") as fh:
                json.dump({"commands": {"lint": "true"}, "verify": {"mode": "rendered"}}, fh)
            env = dict(os.environ, REIN_CACHE_DIR=os.path.join(root, ".cache"),
                       REIN_GATE_LOG_DIR=os.path.join(root, ".log"))

            def gate(*flags):
                return subprocess.run([sys.executable, REIN, "gate", root, "--json", "--tier", "task", *flags],
                                      capture_output=True, text=True, env=env).returncode
            self.assertEqual(gate(), 0)
            self.assertEqual(gate("--keep-policy"), 126, "a render is required and none was recorded")


if __name__ == "__main__":
    unittest.main()
