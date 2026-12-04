"""Candidate-level Verification is run once per repo, not once per task.

A task's Verification that is the repo's own full verification (`gate.fullVerify`, `commands.test`,
`commands.build`) is deferred: the task gate runs only the targeted part, the repo gate runs the
deferred commands once on the integrated tree (or the integration's certification owns them, when
`gate.integrationReady` scopes the repo gate). Deferred is never reported as passed.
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
import gate_run  # noqa: E402
import ship  # noqa: E402
import ship_decide as sd  # noqa: E402
import ship_state as ss  # noqa: E402

ENV = {"APP_DB": "app_test_x"}
CONFIG = {"commands": {"test": "mise run test", "build": "pnpm build"},
          "gate": {"fullVerify": ["mise run verify"]}}


def gate_report(test_command="mise run test", cached=False):
    step = {"slot": "test", "command": test_command, "executedCommand": test_command, "outcome": "ok",
            "exitCode": 0, "invocable": True, "outputHead": [], "errorLines": [], "cached": cached}
    return json.dumps({"decision": {"decision": "green"},
                       "report": {"results": {"test": step}, "envDigest": gate_cache.env_digest(ENV)}})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.wt = os.path.join(self.tmp.name, "wt")
        os.makedirs(self.wt)
        for args in (("init", "-q"), ("config", "user.email", "t@e.x"), ("config", "user.name", "t")):
            subprocess.run(["git", "-C", self.wt, *args], check=True, capture_output=True)
        with open(os.path.join(self.wt, "flow.config.json"), "w", encoding="utf-8") as fh:
            json.dump(CONFIG, fh)
        with open(os.path.join(self.wt, "a.py"), "w", encoding="utf-8") as fh:
            fh.write("x = 1\n")
        subprocess.run(["git", "-C", self.wt, "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", self.wt, "commit", "-qm", "a"], check=True, capture_output=True)
        self.ran, self.said, self.results = [], [], {}
        saved = ship.run_task_verification

        def verify(command, path, timeout, env=None, **kw):
            self.ran.append(command)
            code, text = self.results.get(command, (0, ""))
            return code, text
        ship.run_task_verification = verify
        self.addCleanup(setattr, ship, "run_task_verification", saved)
        saved_guard = ship._guard.run_guard
        ship._guard.run_guard = lambda *a, **k: ([], "")
        self.addCleanup(setattr, ship._guard, "run_guard", saved_guard)
        self.log = os.path.join(self.tmp.name, "gates.jsonl")

    def driver(self, runner, verification="", task_type="implementation"):
        drv = ship._Driver.__new__(ship._Driver)
        drv.state = ss.ShipState(change="c", plan_path="")
        drv.state.tasks["T1"] = ss.TaskState(id="T1", repo="api", deps=[], human_review=False,
                                             verification=verification, type=task_type,
                                             status="gating", dispatch_id="d1")
        drv.state.worktree_paths = {"api": self.wt}
        drv.ctx, drv.cfg = {"repos": {}}, sd.ShipConfig()
        drv.say = self.said.append
        drv.gate_runner = runner
        drv.gate_log_path = lambda: self.log
        drv.root_protected = lambda: []
        drv.worktree_env = lambda repo, path: dict(ENV)
        drv.save = lambda: None
        drv.base_ref = lambda repo: "main"
        return drv

    def entries(self):
        return ship._gate_log.read(self.log)


class TaskGate(Base):
    def run_task(self, verification, task_type="implementation"):
        self.gate_options = []

        def runner(path, unit_only, timeout=900.0, **kw):
            self.gate_options.append(kw)
            return 0, gate_report()
        drv = self.driver(runner, verification, task_type)
        return drv.run_gate(sd.RunGate("T1", task_type != "verification"))

    def test_a_candidate_level_verification_is_not_run_at_the_task_gate(self):
        verdict = self.run_task("`mise run verify`")
        self.assertEqual((verdict.exit_code, verdict.deferred), (0, ["mise run verify"]))
        self.assertEqual(self.ran, [])
        [entry] = self.entries()
        self.assertEqual(entry["verificationDeferred"], ["mise run verify"])
        self.assertNotIn("verification", entry)
        [line] = [s for s in self.said if "deferred" in s]
        self.assertIn("T1 verification deferred to the candidate: mise run verify", line)
        self.assertIn("not passed", line)

    def test_the_targeted_part_still_runs_and_the_rest_is_deferred(self):
        verdict = self.run_task("`pytest tests/test_a.py && mise run verify && pnpm build`")
        self.assertEqual((verdict.exit_code, verdict.deferred), (0, ["mise run verify", "pnpm build"]))
        self.assertEqual(self.ran, ["pytest tests/test_a.py"])
        [entry] = self.entries()
        self.assertEqual(entry["verification"], "exit 0 $ pytest tests/test_a.py")

    def test_a_red_targeted_part_is_still_red(self):
        self.results["pytest tests/test_a.py"] = (1, "FAILED tests/test_a.py::test_x")
        verdict = self.run_task("`pytest tests/test_a.py && mise run verify`")
        self.assertEqual(verdict.exit_code, 1)
        self.assertIn("pytest tests/test_a.py", verdict.reason)

    def test_a_targeted_verification_defers_nothing(self):
        verdict = self.run_task("`pytest tests/test_a.py`")
        self.assertEqual((verdict.deferred, self.ran), ([], ["pytest tests/test_a.py"]))
        self.assertNotIn("verificationDeferred", self.entries()[0])

    def test_a_verification_task_whose_check_is_all_candidate_level_runs_the_task_tier(self):
        verdict = self.run_task("`mise run verify`", "verification")
        self.assertEqual((verdict.exit_code, verdict.deferred, self.ran), (0, ["mise run verify"], []))
        [options] = self.gate_options
        self.assertEqual((options["tier"], options["keep_policy"]), ("task", True))
        [entry] = self.entries()
        self.assertEqual(entry["tier"], "task")
        self.assertIn("candidate-level", entry["scope"])

    def test_an_unrelated_green_does_not_count_a_deferred_command_as_run(self):
        # The gate's own `test` step ran `mise run test`; the deferral is still recorded, never "passed".
        verdict = self.run_task("`mise run test`")
        self.assertEqual((verdict.deferred, self.ran), (["mise run test"], []))

    def test_the_full_suite_fallback_of_a_fix_task_is_deferred_by_the_same_rule(self):
        state = ss.ShipState(change="c", plan_path="")
        state.worktree_paths["api"] = self.wt
        fix = ss.TaskState(id="GATE1-api", repo="api", deps=[], human_review=False, verification="",
                           type="implementation", last_failure="the suite failed somewhere")
        resolved = {"commands": {"test": "mise run test"}}
        command = ship.fix_verification(fix, {"tasks": []}, state, self.wt, resolved)
        self.assertEqual(command, "`mise run test` (the repo's full test suite)")
        verdict = self.run_task(command)
        self.assertEqual((verdict.exit_code, verdict.deferred, self.ran), (0, ["mise run test"], []))

    def test_a_fix_task_never_inherits_a_candidate_level_original_as_its_evidence(self):
        state = ss.ShipState(change="c", plan_path="")
        state.worktree_paths["api"] = self.wt
        state.tasks["T9"] = ss.TaskState(id="T9", repo="api", deps=[], human_review=False, type="implementation",
                                         verification="`pytest tests/test_a.py && mise run verify`",
                                         status="done", touched=["a.py"])
        fix = ss.TaskState(id="AUDIT1-api", repo="api", deps=[], human_review=False, verification="",
                           type="implementation", audit_findings="BLOCKING: a.py:1 is wrong")
        plan = {"tasks": [{"id": "T9", "repo": "api"}]}
        out = ship.fix_verification(fix, plan, state, self.wt, CONFIG)
        self.assertTrue(out.startswith("`pytest tests/test_a.py` (the Verification of T9"), out)
        state.tasks["T9"].verification = "`mise run verify`"
        out = ship.fix_verification(fix, plan, state, self.wt, CONFIG)
        self.assertIn("(the repo's full test suite)", out)


class RepoGate(Base):
    def setUp(self):
        super().setUp()
        self.handoff = ((), "gate.integrationReady is not configured")
        saved = (ship._ready.resolve, ship._ready.base_commit)
        ship._ready.resolve = lambda path, base: self.handoff
        ship._ready.base_commit = lambda path, ref: "b" * 40
        self.addCleanup(lambda: (setattr(ship._ready, "resolve", saved[0]),
                                 setattr(ship._ready, "base_commit", saved[1])))
        self.gate_calls = []

    def run_repo(self, deferred, out=None, code=0, recheck=(), runner=None):
        def default(path, unit_only, timeout=900.0, **kw):
            self.gate_calls.append(kw)
            return code, out if out is not None else gate_report("something else")
        drv = self.driver(runner or default)
        drv.state.integration_bases = {}
        return drv.repo_gate_job(sd.RunRepoGate("api", tuple(recheck), tuple(deferred)))()

    def test_without_a_handoff_the_deferred_commands_run_once_each_in_order(self):
        verdict = self.run_repo(["mise run verify", "pnpm build", "mise  run   verify"])
        self.assertEqual(self.ran, ["mise run verify", "pnpm build"])
        self.assertEqual((verdict.exit_code, verdict.deferred_to_certification), (0, []))
        [entry] = self.entries()
        self.assertEqual(entry["deferredRun"], ["exit 0 $ mise run verify", "exit 0 $ pnpm build"])
        self.assertNotIn("certificationOwns", entry)
        self.assertTrue(any("the deferred verification ran once" in s for s in self.said))

    def test_a_command_the_full_gate_just_ran_uncached_on_the_same_tree_is_not_run_again(self):
        verdict = self.run_repo(["mise run test", "mise run verify"], out=gate_report("mise run test"))
        self.assertEqual((verdict.exit_code, self.ran), (0, ["mise run verify"]))
        [entry] = self.entries()
        self.assertIn("reused gate step test", entry["deferredReused"][0])
        self.assertEqual(entry["deferredRun"], ["exit 0 $ mise run verify"])

    def test_a_cached_gate_step_does_not_stand_in_for_the_run(self):
        self.run_repo(["mise run test"], out=gate_report("mise run test", cached=True))
        self.assertEqual(self.ran, ["mise run test"])

    def test_a_tree_changed_by_the_gate_runs_the_command(self):
        def runner(path, unit_only, timeout=900.0, **kw):
            with open(os.path.join(path, "generated.py"), "w", encoding="utf-8") as fh:
                fh.write("y = 2\n")
            return 0, gate_report("mise run test")
        self.run_repo(["mise run test"], runner=runner)
        self.assertEqual(self.ran, ["mise run test"])

    def test_with_the_handoff_nothing_deferred_runs_and_it_is_listed(self):
        self.handoff = (("sh", "queue.sh"), "")
        verdict = self.run_repo(["mise run verify", "pnpm build"])
        self.assertEqual(self.ran, [])
        self.assertEqual((verdict.exit_code, verdict.deferred_to_certification), (0, ["mise run verify", "pnpm build"]))
        [options] = self.gate_calls
        self.assertEqual((options["tier"], options["defer_full_test"]), ("task", True))
        [entry] = self.entries()
        self.assertEqual(entry["certificationOwns"], ["mise run verify", "pnpm build"])
        self.assertNotIn("deferredRun", entry)
        self.assertTrue(any("not run here and not passed" in s for s in self.said))

    def test_only_the_handoff_scoped_gate_defers_the_full_test(self):
        self.run_repo([])
        self.assertNotIn("defer_full_test", self.gate_calls[0])
        self.assertEqual(self.gate_calls[0]["tier"], "full")

    def test_a_red_deferred_command_makes_the_repo_gate_red_and_stops_the_rest(self):
        self.results["mise run verify"] = (1, "FAILED tests/test_x.py::test_y - AssertionError: 1 != 2")
        verdict = self.run_repo(["mise run verify", "pnpm build"])
        self.assertEqual(self.ran, ["mise run verify"])
        self.assertEqual(verdict.exit_code, 1)
        self.assertIn("task verification [failed] exit=1 $ mise run verify", verdict.reason)
        self.assertTrue(verdict.checks)
        self.assertEqual(self.entries()[0]["deferredRun"], ["exit 1 $ mise run verify"])
        self.assertEqual(self.entries()[0]["exit"], 1)

    def test_a_queue_timeout_waits_like_the_gate(self):
        self.results["mise run verify"] = (ship._execution.QUEUE_EXIT, "")
        verdict = self.run_repo(["mise run verify"])
        self.assertEqual((verdict.exit_code, verdict.admission_waiting), (126, True))
        self.assertTrue(verdict.inputs)

    def test_a_command_that_cannot_run_is_126(self):
        self.results["mise run verify"] = (126, "mise: command not found")
        verdict = self.run_repo(["mise run verify"])
        self.assertEqual((verdict.exit_code, verdict.admission_waiting), (126, False))
        self.assertIn("could not run", verdict.reason)

    def test_a_red_gate_runs_no_deferred_command(self):
        verdict = self.run_repo(["mise run verify"], code=1, out="boom")
        self.assertEqual((verdict.exit_code, self.ran), (1, []))

    def test_a_recheck_never_touches_the_deferred_commands(self):
        saved = ship.recheck_alone
        ship.recheck_alone = lambda tests, path, timeout, env=None, cancel=None: (0, "")
        self.addCleanup(setattr, ship, "recheck_alone", saved)
        verdict = self.run_repo(["mise run verify"], recheck=["tests/test_x.py::test_y"])
        self.assertEqual((verdict.exit_code, self.ran, verdict.deferred_to_certification), (0, [], []))

    def test_no_deferred_commands_changes_nothing(self):
        verdict = self.run_repo([])
        self.assertEqual((verdict.exit_code, self.ran), (0, []))
        self.assertNotIn("deferredRun", self.entries()[0])


class GatePlan(unittest.TestCase):
    RESOLVED = {"commands": {"test": "make test", "lint": "make lint"}, "gate": {"affected": "full"}}

    def plan(self, **kw):
        return gate_run.plan("/nonexistent", self.RESOLVED, tier="task", changed=["a.py"], base="abc", **kw)

    def test_the_task_tier_runs_the_whole_suite_when_the_selection_is_full(self):
        planned = self.plan()
        self.assertIn(("test", "make test", "make test"), planned["steps"])

    def test_defer_full_test_skips_it_and_says_who_owns_it(self):
        planned = self.plan(defer_full_test=True)
        self.assertEqual([s for s, _c, _k in planned["steps"]], ["lint"])
        self.assertIn("deferred to the integration's certification (gate.integrationReady)", planned["skipped"]["test"])

    def test_the_flag_does_not_touch_other_tiers(self):
        planned = gate_run.plan("/nonexistent", self.RESOLVED, tier="full", defer_full_test=True)
        self.assertIn("test", [s for s, _c, _k in planned["steps"]])


if __name__ == "__main__":
    unittest.main()
