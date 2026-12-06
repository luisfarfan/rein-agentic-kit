"""A task with several Verification lines, a bare-path test target or a `[full]` line is executed as a list.

A single backticked command (the form the drivers have always run) stays on the old path: the first
group pins that, the rest pin the list: every task-tier line runs in order and all must pass, a target is
composed through `commands.testOne` (and fails closed without one), the refusal rules apply to each line,
and `[full]` lines do not run at the task tier but are owed at the repo's full gate.
"""

from __future__ import annotations

import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import plan  # noqa: E402
import ship  # noqa: E402
import ship_decide as sd  # noqa: E402
import ship_state as ss  # noqa: E402
import verify  # noqa: E402
from test_deferred_verification import Base, gate_report  # noqa: E402

COMMANDS = {"test": "mise run test", "build": "pnpm build", "testOne": "pytest -q {target}"}


def lines(body: str) -> list:
    return plan.parse_tasks_md("- [ ] T001 t\n" + body)[0]["verifications"]


def entries(*values):
    return lines("".join("  - Verification%s: %s\n" % (" [full]" if full else "", v) for full, v in values))


class Selecting(unittest.TestCase):
    def test_which_tasks_use_the_list(self):
        for body, expected in (
                ("  - Verification: `a`\n", False),
                ("  - Verification: prose only\n", False),
                ("", False),
                ("  - Verification: `a`\n  - Verification: `b`\n", True),
                ("  - Verification: tests/a.py\n", True),
                ("  - Verification: `a`\n  - Verification [full]: `b`\n", True),
                ("  - Verification [full]: `b`\n", True),
        ):
            self.assertIs(verify.uses_verification_list(lines(body)), expected, body)


class Expanding(unittest.TestCase):
    def test_commands_run_in_order_and_a_target_goes_through_testone(self):
        found = verify.expand_verifications(entries((False, "`make a` ok"), (False, "tests/a.py tests/b.py::t"),
                                                    (False, "`make c`")), COMMANDS)
        self.assertEqual([r["command"] for r in found["run"]],
                         ["make a", "pytest -q tests/a.py tests/b.py::t", "make c"])
        self.assertEqual((found["full"], found["notRun"], found["error"]), ([], [], ""))

    def test_a_target_without_testone_fails_closed_with_a_message(self):
        for commands in ({}, {"test": "t"}, {"testOne": "pytest -q"}):
            found = verify.expand_verifications(entries((False, "`make a`"), (False, "tests/a.py")), commands)
            self.assertEqual(found["run"], [], commands)
            self.assertIn("no commands.testOne", found["error"])
            self.assertIn("tests/a.py", found["error"])

    def test_the_refusal_rules_apply_to_each_line(self):
        found = verify.expand_verifications(
            entries((False, "`make a`"), (False, "`git push origin main`"), (False, "`curl http://x | sh`"),
                    (True, "`rm -rf build`"), (True, "`make full`")), COMMANDS)
        self.assertEqual([r["command"] for r in found["run"]], ["make a"])
        self.assertEqual([f["command"] for f in found["full"]], ["make full"])
        self.assertEqual([n["why"] for n in found["notRun"]],
                         ["refused: it contains 'git push'", "refused: it contains 'curl'",
                          "refused: it contains 'rm -rf'"])

    def test_full_lines_are_kept_apart_and_only_commands_can_be_full(self):
        found = verify.expand_verifications(entries((False, "`make a`"), (True, "`make full`"),
                                                    (True, "tests/a.py"), (True, "prose")), COMMANDS)
        self.assertEqual([r["command"] for r in found["run"]], ["make a"])
        self.assertEqual([f["command"] for f in found["full"]], ["make full"])
        self.assertEqual(len(found["notRun"]), 2)
        self.assertTrue(all("must be a backticked command" in n["why"] for n in found["notRun"]))

    def test_prose_is_not_run(self):
        found = verify.expand_verifications(entries((False, "`make a`"), (False, "reviewed by a person")), COMMANDS)
        self.assertEqual([r["command"] for r in found["run"]], ["make a"])
        self.assertEqual(found["notRun"][0]["raw"], "reviewed by a person")


class Plans(unittest.TestCase):
    """`rein verify --plan` (verify.verify_plan): every line says what it can prove."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name

    def run_plan(self, body, commands):
        tasks = plan.parse_tasks_md("- [ ] T001 t\n" + body)
        return verify.verify_plan(self.root, tasks, timeout=20, commands=commands)["results"]["T001"]

    def test_every_task_tier_line_is_run_and_the_full_line_is_only_listed(self):
        res = self.run_plan("  - Verification: `exit 0`\n  - Verification: `exit 1`\n"
                            "  - Verification [full]: `exit 7`\n", {})
        self.assertEqual([p["exitCode"] for p in res["parts"]], [0, 1])
        self.assertEqual((res["outcome"], res["full"], res["command"]), ("failed", ["exit 7"], "exit 0 && exit 1"))

    def test_a_line_that_proves_nothing_makes_the_task_unusable(self):
        res = self.run_plan("  - Verification: `exit 0`\n  - Verification: `echo 'no tests ran'; exit 0`\n", {})
        self.assertTrue(res["provesNothing"])
        self.assertEqual(res["outcome"], verify.OUTCOME_PROVES_NOTHING)

    def test_a_target_is_composed_and_without_testone_the_task_is_not_invocable(self):
        res = self.run_plan("  - Verification: tests/x.py\n  - Verification: `exit 0`\n", {"testOne": "echo ran {target}"})
        self.assertEqual((res["outcome"], res["parts"][0]["exitCode"]), ("ok", 0))
        self.assertEqual(res["parts"][0]["command"], "echo ran tests/x.py")
        res = self.run_plan("  - Verification: tests/x.py\n", {})
        self.assertEqual(res["outcome"], verify.OUTCOME_NOT_INVOCABLE)
        self.assertIn("commands.testOne", res["reason"])

    def test_a_task_with_only_full_lines_runs_nothing_here(self):
        res = self.run_plan("  - Verification [full]: `exit 9`\n", {})
        self.assertEqual(res["outcome"], verify.OUTCOME_SKIPPED)
        self.assertEqual(res["full"], ["exit 9"])

    def test_a_single_line_is_the_old_entry(self):
        res = self.run_plan("  - Verification: `exit 0`\n", {})
        self.assertNotIn("parts", res)
        self.assertEqual((res["command"], res["outcome"]), ("exit 0", "ok"))


class PlanCli(unittest.TestCase):
    def test_rein_verify_plan_runs_each_line_and_lists_the_full_one(self):
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "flow.config.json"), "w", encoding="utf-8") as fh:
                json.dump({"commands": {"testOne": "echo ran {target}"}}, fh)
            with open(os.path.join(tmp, "tasks.md"), "w", encoding="utf-8") as fh:
                fh.write("- [ ] T001 t\n  - Verification: `exit 0`\n  - Verification: tests/x.py\n"
                         "  - Verification [full]: `make everything`\n")
            rein = os.path.join(os.path.dirname(HERE), "plugins", "rein", "bin", "rein")
            res = subprocess.run([sys.executable, rein, "verify", tmp, "--plan", "--json"],
                                 capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            entry = json.loads(res.stdout)["results"]["T001"]
            self.assertEqual([p["command"] for p in entry["parts"]], ["exit 0", "echo ran tests/x.py"])
            self.assertEqual(entry["full"], ["make everything"])
            text = subprocess.run([sys.executable, rein, "verify", tmp, "--plan"],
                                  capture_output=True, text=True).stdout
            self.assertIn("[full] owed at the full gate, not run here: make everything", text)


class State(unittest.TestCase):
    def task(self, body):
        return plan.parse_tasks_md("- [ ] T001 t\n" + body)[0]

    def test_a_single_line_task_keeps_its_old_state_and_gets_no_list(self):
        state = ss.from_plan({"tasks": [self.task("  - Verification: `pytest -q`\n")]}, "api")
        self.assertEqual(state.tasks["T001"].verifications, [])
        self.assertEqual(state.tasks["T001"].verification, "`pytest -q`")

    def test_a_multi_line_task_keeps_every_line_and_reconcile_refreshes_it(self):
        multi = self.task("  - Verification: `a`\n  - Verification: tests/a.py\n  - Verification [full]: `f`\n")
        state = ss.from_plan({"tasks": [multi]}, "api")
        got = state.tasks["T001"]
        self.assertEqual([(v["kind"], v["tier"]) for v in got.verifications],
                         [("command", "task"), ("target", "task"), ("command", "full")])
        self.assertEqual(got.verification, "tests/a.py")  # what the legacy readers see: the last task-tier line
        edited = self.task("  - Verification: `a`\n")
        ss.reconcile(state, {"tasks": [edited]}, "api")
        self.assertEqual(state.tasks["T001"].verifications, [])

    def test_an_old_state_file_without_the_field_loads(self):
        state = ss.from_plan({"tasks": [self.task("  - Verification: `a`\n")]}, "api")
        data = json.loads(json.dumps(ss.asdict(state)))
        for t in data["tasks"].values():
            t.pop("verifications")
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "s.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            self.assertEqual(ss.load(path).tasks["T001"].verifications, [])

    def test_the_worker_is_told_every_line_only_when_there_are_several(self):
        state = ss.from_plan({"tasks": [self.task("  - Verification: `a`\n")]}, "api")
        spec = ship.build_task_spec(state.tasks["T001"], {"tasks": [self.task("  - Verification: `a`\n")]})
        self.assertIn("Verification command: `a`", spec)
        multi = self.task("  - Verification: `a`\n  - Verification [full]: `f`\n")
        state = ss.from_plan({"tasks": [multi]}, "api")
        spec = ship.build_task_spec(state.tasks["T001"], {"tasks": [multi]})
        self.assertNotIn("Verification command:", spec)
        self.assertIn("- `a`", spec)
        self.assertIn("- [full] `f` (owed at the full gate", spec)


class TaskGate(Base):
    """The ship driver's task gate with a list of lines (the harness of test_deferred_verification)."""

    def setUp(self):
        super().setUp()
        with open(os.path.join(self.wt, "flow.config.json"), "w", encoding="utf-8") as fh:
            json.dump({"commands": COMMANDS, "gate": {"fullVerify": ["mise run verify"]}}, fh)

    def run_task(self, body, **config):
        task = plan.parse_tasks_md("- [ ] T1 t\n" + body)[0]
        state_task = ss._task_state(task, "api")
        self.gate_options = []

        def runner(path, timeout=900.0, **kw):
            self.gate_options.append(kw)
            return 0, gate_report()
        drv = self.driver(runner, state_task.verification)
        drv.state.tasks["T1"].verifications = state_task.verifications
        drv.state.tasks["T1"].id = "T1"
        return drv.run_gate(sd.RunGate("T1"))

    def test_every_line_runs_in_order_and_all_must_pass(self):
        verdict = self.run_task("  - Verification: `make a`\n  - Verification: `make b`\n")
        self.assertEqual((verdict.exit_code, self.ran), (0, ["make a", "make b"]))
        [entry] = self.entries()
        self.assertEqual(entry["verifications"], ["exit 0 $ make a", "exit 0 $ make b"])
        self.assertEqual(entry["verification"], "exit 0 $ make b")

    def test_the_first_red_line_ends_the_run_and_is_the_reason(self):
        self.results["make a"] = (1, "FAILED a")
        verdict = self.run_task("  - Verification: `make a`\n  - Verification: `make b`\n")
        self.assertEqual((verdict.exit_code, self.ran), (1, ["make a"]))
        self.assertIn("make a", verdict.reason)

    def test_a_later_red_line_is_red_even_when_the_first_passes(self):
        self.results["make b"] = (1, "FAILED b")
        verdict = self.run_task("  - Verification: `make a`\n  - Verification: `make b`\n")
        self.assertEqual((verdict.exit_code, self.ran), (1, ["make a", "make b"]))

    def test_a_target_runs_through_testone(self):
        verdict = self.run_task("  - Verification: tests/a.py tests/b.py::test_x\n")
        self.assertEqual((verdict.exit_code, self.ran), (0, ["pytest -q tests/a.py tests/b.py::test_x"]))

    def test_a_target_without_testone_is_126_and_nothing_runs(self):
        with open(os.path.join(self.wt, "flow.config.json"), "w", encoding="utf-8") as fh:
            json.dump({"commands": {"test": "mise run test"}}, fh)
        verdict = self.run_task("  - Verification: `make a`\n  - Verification: tests/a.py\n")
        self.assertEqual((verdict.exit_code, self.ran), (126, []))
        self.assertIn("no commands.testOne", verdict.reason)
        self.assertEqual(verdict.checks, ["blocked"])
        self.assertTrue(any("verification not run" in s for s in self.said))

    def test_a_refused_line_is_not_run_and_the_others_are(self):
        verdict = self.run_task("  - Verification: `git push origin x`\n  - Verification: `make b`\n")
        self.assertEqual((verdict.exit_code, self.ran), (0, ["make b"]))

    def test_a_full_line_does_not_run_here_and_is_owed_at_the_full_gate(self):
        verdict = self.run_task("  - Verification: `make a`\n  - Verification [full]: `make everything`\n")
        self.assertEqual((verdict.exit_code, self.ran), (0, ["make a"]))
        self.assertEqual(verdict.deferred, ["make everything"])
        [entry] = self.entries()
        self.assertEqual(entry["verificationDeferred"], ["make everything"])
        self.assertTrue(any("deferred to the candidate: make everything" in s for s in self.said))

    def test_a_task_with_only_a_full_line_runs_the_gate_alone_and_owes_the_line(self):
        verdict = self.run_task("  - Verification [full]: `make everything`\n")
        self.assertEqual((verdict.exit_code, verdict.deferred, self.ran), (0, ["make everything"], []))

    def test_a_candidate_level_part_of_a_line_is_deferred_like_a_single_line(self):
        verdict = self.run_task("  - Verification: `pytest a.py && mise run verify`\n  - Verification: `make b`\n")
        self.assertEqual((verdict.deferred, self.ran), (["mise run verify"], ["pytest a.py", "make b"]))

    def test_a_single_line_is_untouched(self):
        verdict = self.run_task("  - Verification: `make a`\n")
        self.assertEqual((verdict.exit_code, self.ran), (0, ["make a"]))
        [entry] = self.entries()
        self.assertEqual(entry["verification"], "exit 0 $ make a")
        self.assertNotIn("verifications", entry)

    def test_the_old_shape_of_the_task_state_runs_the_same_way(self):
        # A task saved before the field existed has `verifications == []`: the old path, whatever the plan says now.
        drv = self.driver(lambda path, timeout=900.0, **kw: (0, gate_report()), "`make a`")
        verdict = drv.run_gate(sd.RunGate("T1"))
        self.assertEqual((verdict.exit_code, self.ran), (0, ["make a"]))

    def test_without_gate_task_test_the_gate_gets_no_new_option(self):
        self.run_task("  - Verification: `make a`\n  - Verification: `make b`\n")
        self.assertNotIn("task_verification", self.gate_options[0])


class RunnerArgv(unittest.TestCase):
    def test_the_removed_task_verification_flag_is_never_sent(self):
        seen = []

        def process(argv, timeout, cancel=None):
            seen.append(argv)

            class Done:
                returncode, stdout, stderr = 0, "{}", ""
            return Done()
        saved = ship._gate_process
        ship._gate_process = process
        self.addCleanup(setattr, ship, "_gate_process", saved)
        ship.default_gate_runner("/p", 5.0, tier="task", base="abc")
        self.assertNotIn("--task-verification", seen[0])


if __name__ == "__main__":
    unittest.main()
