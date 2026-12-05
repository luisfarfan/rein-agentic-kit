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

        def runner(path, unit_only, timeout=900.0, **kw):
            self.gate_options.append(kw)
            return 0, gate_report()
        drv = self.driver(runner, state_task.verification)
        drv.state.tasks["T1"].verifications = state_task.verifications
        drv.state.tasks["T1"].id = "T1"
        return drv.run_gate(sd.RunGate("T1", True))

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
        drv = self.driver(lambda path, unit_only, timeout=900.0, **kw: (0, gate_report()), "`make a`")
        verdict = drv.run_gate(sd.RunGate("T1", True))
        self.assertEqual((verdict.exit_code, self.ran), (0, ["make a"]))

    def test_without_gate_task_test_the_gate_gets_no_new_option(self):
        self.run_task("  - Verification: `make a`\n  - Verification: `make b`\n")
        self.assertNotIn("task_verification", self.gate_options[0])

    def test_with_task_test_affected_a_runnable_verification_is_declared_to_the_gate(self):
        with open(os.path.join(self.wt, "flow.config.json"), "w", encoding="utf-8") as fh:
            json.dump({"commands": COMMANDS, "gate": {"taskTest": "affected", "fullVerify": ["mise run verify"]}}, fh)
        self.run_task("  - Verification: `make a`\n")
        self.assertIs(self.gate_options[0].get("task_verification"), True)
        self.run_task("  - Verification: prose only\n")
        self.assertNotIn("task_verification", self.gate_options[0])
        self.run_task("  - Verification: `mise run verify`\n")  # candidate-level: no selection of its own
        self.assertNotIn("task_verification", self.gate_options[0])
        self.run_task("  - Verification [full]: `make f`\n")
        self.assertNotIn("task_verification", self.gate_options[0])


SCENARIOS = r"""
import json, os, subprocess, sys, tempfile
sys.path.insert(0, sys.argv[1])
import gate_cache, ship, ship_decide as sd, ship_state as ss

tmp = tempfile.mkdtemp()
wt = os.path.join(tmp, "wt")
os.makedirs(wt)
for args in (("init", "-q"), ("config", "user.email", "t@e.x"), ("config", "user.name", "t")):
    subprocess.run(["git", "-C", wt, *args], check=True, capture_output=True)
with open(os.path.join(wt, "flow.config.json"), "w") as fh:
    json.dump({"commands": {"test": "mise run test", "build": "pnpm build"},
               "gate": {"fullVerify": ["mise run verify"]}}, fh)
with open(os.path.join(wt, "a.py"), "w") as fh:
    fh.write("x = 1\n")
subprocess.run(["git", "-C", wt, "add", "."], check=True, capture_output=True)
subprocess.run(["git", "-C", wt, "commit", "-qm", "a"], check=True, capture_output=True)
ENV = {"APP_DB": "x"}
ran, said, results = [], [], {"make red": (1, "FAILED red")}
ship.run_task_verification = lambda command, path, timeout, env=None, **kw: (ran.append(command),
                                                                              results.get(command, (0, "")))[1]
ship._guard.run_guard = lambda *a, **k: ([], "")
report = json.dumps({"decision": {"decision": "green"}, "report": {"results": {"test": {
    "slot": "test", "command": "mise run test", "outcome": "ok", "exitCode": 0, "invocable": True,
    "outputHead": [], "errorLines": [], "cached": False}}, "envDigest": gate_cache.env_digest(ENV)}})
out = []
for verification, task_type in (("`make a`", "implementation"), ("`make red`", "implementation"),
                                ("`pytest a.py && mise run verify`", "implementation"), ("`mise run verify`", "verification"),
                                ("some prose", "implementation"), ("", "implementation"), ("`make a`", "manual")):
    del ran[:], said[:]
    log = os.path.join(tmp, "g.jsonl")
    if os.path.exists(log):
        os.remove(log)
    options = []
    def runner(path, unit_only, timeout=900.0, **kw):
        options.append(sorted(kw))
        return 0, report
    drv = ship._Driver.__new__(ship._Driver)
    drv.state = ss.ShipState(change="c", plan_path="")
    drv.state.tasks["T1"] = ss.TaskState(id="T1", repo="api", deps=[], human_review=False,
                                         verification=verification, type=task_type, status="gating",
                                         dispatch_id="d1")
    drv.state.worktree_paths = {"api": wt}
    drv.ctx, drv.cfg = {"repos": {}}, sd.ShipConfig()
    drv.say = said.append
    drv.gate_runner = runner
    drv.gate_log_path = lambda: log
    drv.root_protected = lambda: []
    drv.worktree_env = lambda repo, path: dict(ENV)
    drv.save = lambda: None
    drv.base_ref = lambda repo: "main"
    v = drv.run_gate(sd.RunGate("T1", task_type != "verification"))
    entries = ship._gate_log.read(log)
    for e in entries:
        for k in ("at", "reinVersion", "treeState", "head", "worktree", "base", "baseReason"):
            e.pop(k, None)
        for slot in e.get("slots", []):
            for k in ("elapsedMs", "runMs", "queueMs", "budgetSeconds"):
                slot.pop(k, None)
    out.append({"case": [verification, task_type], "exit": v.exit_code, "reason": v.reason, "deferred": v.deferred,
                "checks": v.checks, "ran": list(ran), "said": [x.replace(wt, "<wt>") for x in said],
                "options": options, "entries": entries})
print(json.dumps(out, sort_keys=True))
"""


class TheOldPathIsUntouched(unittest.TestCase):
    """The same single-line scenarios under the code this work started from and under this code print the same."""

    BEFORE = "99de2de"

    def run_scenarios(self, lib: str) -> list:
        import subprocess
        res = subprocess.run([sys.executable, "-c", SCENARIOS, lib], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        return json.loads(res.stdout)

    def test_single_line_task_gates_are_identical_before_and_after(self):
        import subprocess
        import tempfile
        repo = os.path.dirname(HERE)
        if subprocess.run(["git", "-C", repo, "cat-file", "-e", self.BEFORE + "^{commit}"],
                          capture_output=True).returncode:
            self.skipTest("the commit before this change is not in this clone")
        with tempfile.TemporaryDirectory() as tmp:
            archive = subprocess.run(["git", "-C", repo, "archive", self.BEFORE, "plugins/rein/lib"],
                                     capture_output=True, check=True)
            subprocess.run(["tar", "-x", "-C", tmp], input=archive.stdout, check=True)
            before = self.run_scenarios(os.path.join(tmp, "plugins", "rein", "lib"))
        after = self.run_scenarios(os.path.join(repo, "plugins", "rein", "lib"))
        self.assertEqual(len(after), 7)
        self.assertEqual(after, before)
        self.assertTrue(any(c["ran"] for c in after))  # the scenarios did run Verifications


class RunnerArgv(unittest.TestCase):
    def test_the_flag_is_sent_only_when_asked(self):
        seen = []

        def process(argv, timeout, cancel=None):
            seen.append(argv)

            class Done:
                returncode, stdout, stderr = 0, "{}", ""
            return Done()
        saved = ship._gate_process
        ship._gate_process = process
        self.addCleanup(setattr, ship, "_gate_process", saved)
        ship.default_gate_runner("/p", True, 5.0, tier="task", base="abc")
        ship.default_gate_runner("/p", True, 5.0, tier="task", base="abc", task_verification=True)
        self.assertNotIn("--task-verification", seen[0])
        self.assertIn("--task-verification", seen[1])


if __name__ == "__main__":
    unittest.main()
