"""Defects experiment E4 found running REIN unconfigured on a Rust project (F01-F10, F17, F19).

Every barrier REIN puts in front of a change (the task gate, the "proves nothing" guard, `rein status`)
was shaped by Python/JS and failed open in another stack: it passed without running a test. Each case
here is a negative control: a red test must turn the barrier red, or the barrier must say it could not tell.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REIN = os.path.join(os.path.dirname(HERE), "plugins", "rein", "bin", "rein")
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import affected  # noqa: E402
import delivery  # noqa: E402
import gate_declared  # noqa: E402
import integration_ready  # noqa: E402
import project_brief  # noqa: E402
import gate  # noqa: E402
import gate_log  # noqa: E402
import status  # noqa: E402
import plan_check  # noqa: E402
import verify  # noqa: E402

GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com", GIT_CONFIG_GLOBAL="/dev/null",
               GIT_CONFIG_SYSTEM="/dev/null", LC_ALL="C")

RUST = {"stack": "rust", "commands": {"test": "cargo test", "testOne": "cargo test {target}"}}
PY = {"stack": "python", "commands": {"test": "uv run pytest -q tests/unit",
                                      "testOne": "uv run pytest -q {target}"}}
NODE = {"stack": "node", "packageManager": "pnpm", "commands": {"test": "pnpm vitest run"}}


class Repo(unittest.TestCase):
    """A throwaway git repository on `main` plus a feature branch, with state kept inside the sandbox."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.realpath(os.path.join(self.tmp, "proj"))
        os.makedirs(self.root)
        self.env = dict(GIT_ENV, REIN_GATE_LOG_DIR=os.path.join(self.tmp, "logs"),
                        REIN_CACHE_DIR=os.path.join(self.tmp, "cache"),
                        REIN_STATE_DIR=os.path.join(self.tmp, "state"))
        self.git("init", "-q", "-b", "main")

    def git(self, *args):
        proc = subprocess.run(["git", "-C", self.root, *args], capture_output=True, text=True, env=self.env)
        if proc.returncode:
            raise AssertionError("git %s failed: %s" % (" ".join(args), proc.stderr))
        return proc.stdout.strip()

    def write(self, rel, text=""):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def config(self, **cfg):
        self.write("flow.config.json", json.dumps(cfg))

    def commit(self, message="c"):
        self.git("add", "-A", "--", ".", ":(exclude).rein")
        self.git("commit", "-q", "-m", message)

    def rein(self, *args, cwd=None):
        return subprocess.run([sys.executable, REIN, *args], capture_output=True, text=True, env=self.env,
                              cwd=cwd or self.root)

    def snapshot(self):
        out = {}
        for folder in (self.root, os.path.join(self.tmp, "logs"), os.path.join(self.tmp, "cache"),
                       os.path.join(self.tmp, "state")):
            for base, dirs, names in os.walk(folder):
                dirs[:] = [d for d in dirs if d != ".git"]
                for name in names:
                    path = os.path.join(base, name)
                    with open(path, "rb") as fh:
                        out[path] = fh.read()
        return out


class TestUnmappedStackNeverPassesSilently(unittest.TestCase):
    """F01: the mapper answers "no tests affected" only for files it can reason about."""

    def compute(self, changed, resolved=RUST):
        return affected.compute("/nonexistent-root", resolved, changed)

    def test_a_source_file_of_an_unmapped_stack_runs_the_whole_suite(self):
        out = self.compute(["crates/schema/src/validate.rs"])
        self.assertEqual(out["mode"], "full", out)
        self.assertIn("crates/schema/src/validate.rs", out["reason"])
        self.assertIn("cannot map", out["reason"])

    def test_prose_and_media_alone_still_select_nothing(self):
        out = self.compute(["README.md", "docs/guide.rst", "assets/logo.png", "LICENSE"])
        self.assertEqual((out["mode"], out["targets"]), ("none", []), out)

    def test_one_unmappable_file_among_docs_is_enough(self):
        self.assertEqual(self.compute(["README.md", "src/lib.rs"])["mode"], "full")

    def test_a_manifest_or_script_is_code_the_mapper_cannot_reason_about(self):
        for path in ("Cargo.toml", "Cargo.lock", "build.rs", "Makefile", "scripts/ci.sh", "go.mod", "config.yml"):
            with self.subTest(path=path):
                self.assertEqual(self.compute([path])["mode"], "full", path)

    def test_a_stack_with_no_name_at_all_is_unmapped_too(self):
        cfg = {"commands": {"test": "make test", "testOne": "make test T={target}"}}
        self.assertEqual(self.compute(["src/main.c"], cfg)["mode"], "full")

    def test_python_files_in_an_unmapped_stack_keep_their_mapping(self):
        self.assertEqual(self.compute(["scripts/gen.py"])["mode"], "none")

    def test_prose_and_media_inside_test_or_fixture_directories_are_unmappable(self):
        for path in ("tests/fixtures/expected.txt", "crates/x/tests/data/golden.svg", "test/input.md",
                     "src/testdata/case.txt", "web/__snapshots__/a.svg", "golden/out.txt", "golden_files/a.md",
                     "spec/fixtures/note.rst"):
            with self.subTest(path=path):
                self.assertEqual(self.compute([path])["mode"], "full", path)
        self.assertEqual(self.compute(["docs/guide.md", "assets/logo.svg"])["mode"], "none")

    def test_the_directory_names_are_compared_without_regard_to_case(self):
        for path in ("Tests/README.md", "src/Fixtures/a.png", "TestData/x.txt", "web/__Snapshots__/a.svg",
                     "Golden/out.txt"):
            with self.subTest(path=path):
                self.assertEqual(self.compute([path])["mode"], "full", path)

    def test_the_same_files_stay_unselected_in_python_and_node(self):
        for resolved in (PY, NODE):
            self.assertEqual(self.compute(["tests/fixtures/expected.txt"], resolved)["mode"], "none")

    # What REIN already maps does not change by a byte: these are the answers it gave before F01.
    def test_python_and_node_keep_answering_none_for_files_outside_their_mapping(self):
        for path in ("config/x.yml", "scripts/run.sh", "Makefile", "data.json", "src/ext.c", "src/lib.rs"):
            with self.subTest(path=path):
                py = self.compute([path], PY)
                self.assertEqual((py["mode"], py["reason"]), ("none", "no test is affected by the changed files"))
                node = self.compute([path], NODE)
                self.assertEqual((node["mode"], node["reason"]), ("none", "no test is affected by the changed files"))


class TestTaskGateEndToEnd(Repo):
    """The E4 negative control: a red test committed on the branch must turn the task gate red."""

    def project(self, cfg, tracked=("src/lib.rs",)):
        self.config(**cfg)
        self.write("README.md", "base\n")
        self.commit("base")
        self.git("checkout", "-q", "-b", "feature")
        for rel in tracked:
            self.write(rel, "changed\n")
        self.commit("feature")

    def test_a_red_test_command_turns_the_task_gate_red_for_a_file_the_mapper_does_not_know(self):
        self.project({"commands": {"test": "sh -c 'echo cargo-says-red; exit 1'", "testOne": "echo {target}"}})
        res = self.rein("gate", self.root, "--tier", "task", "--base", "main", "--no-cache")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("FAIL", res.stdout)
        self.assertIn("src/lib.rs", res.stdout)  # the log says why the whole suite ran

    def test_the_reason_is_in_the_json_report(self):
        self.project({"commands": {"test": "true", "testOne": "echo {target}"}})
        res = self.rein("gate", self.root, "--tier", "task", "--base", "main", "--no-cache", "--json")
        report = json.loads(res.stdout)["report"]
        self.assertEqual(report["affected"]["mode"], "full")
        self.assertIn("src/lib.rs", report["affected"]["reason"])
        self.assertEqual(report["results"]["test"]["outcome"], "ok")

    def test_a_python_project_is_unchanged_a_file_with_no_test_selects_none(self):
        self.project({"stack": "python", "commands": {"test": "sh -c 'exit 1'",
                                                      "testOne": "echo {target}"}}, tracked=("pkg/mod.py",))
        res = self.rein("gate", self.root, "--tier", "task", "--base", "main", "--no-cache")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("no test is affected", res.stdout)


class TestAnnouncedMatchesExecuted(Repo):
    """F07: `context`'s `unknown` says what the task gate does; it must be what the task gate does."""

    def announced(self):
        resolved = json.loads(self.rein("context", self.root, "--json").stdout)
        [item] = [u for u in resolved["unknown"] if u["what"] == "gate.affected strategy"]
        return resolved, item["consequence"]

    def test_an_unmapped_stack_announces_the_whole_suite_and_runs_it(self):
        self.config(stack="rust", commands={"test": "cargo test", "testOne": "cargo test {target}"})
        self.write("src/lib.rs", "x\n")
        self.commit("base")
        resolved, text = self.announced()
        self.assertEqual(affected.describe(resolved)["unmapped"], "full")
        self.assertIn("runs the whole suite unless every changed file is Python/JS source", text)
        executed = affected.compute(self.root, resolved, ["src/lib.rs"])
        self.assertEqual(executed["mode"], "full")

    def test_a_mapped_stack_announces_a_selection_and_makes_one(self):
        self.config(stack="python", commands={"test": "pytest", "testOne": "pytest {target}"})
        self.write("pkg/mod.py", "x = 1\n")
        self.commit("base")
        resolved, text = self.announced()
        self.assertEqual(affected.describe(resolved)["unmapped"], "selection")
        self.assertNotIn("whole suite", text)
        self.assertIn("runs only the tests the change reaches", text)
        executed = affected.compute(self.root, resolved, ["config/x.yml"])
        self.assertEqual(executed["mode"], "none")

    def test_with_no_testone_there_is_no_selection_and_the_whole_suite_is_announced_and_run(self):
        self.config(commands={"test": "make test"})
        self.write("a.c", "x\n")
        self.commit("base")
        resolved, text = self.announced()
        self.assertEqual(text, "the task gate runs the whole suite")
        self.assertEqual(affected.compute(self.root, resolved, ["a.c"])["mode"], "full")

    def test_the_announcement_comes_from_the_function_that_decides(self):
        for cfg in (RUST, PY, NODE, {"commands": {"test": "make test"}}):
            with self.subTest(stack=cfg.get("stack")):
                described = affected.describe(cfg)
                self.assertEqual(described["strategy"], affected.strategy(cfg))
                probe = "src/odd.zzz"
                mode = affected.compute("/nonexistent-root", cfg, [probe])["mode"]
                self.assertEqual(described["unmapped"] == "full", mode == "full", (described, mode))


CARGO_ZERO = """   Compiling motive-connect-schema v0.1.0 (/x/crates/schema)
    Finished `test` profile [unoptimized + debuginfo] target(s) in 3.2s
     Running unittests src/lib.rs (target/debug/deps/schema-44f)

running 0 tests

test result: ok. 0 passed; 0 failed; 0 ignored; 0 measured; 11 filtered out; finished in 0.00s

     Running tests/adapter.rs (target/debug/deps/adapter-5db)

running 0 tests

test result: ok. 0 passed; 0 failed; 0 ignored; 0 measured; 4 filtered out; finished in 0.00s

   Doc-tests motive_connect_schema

running 0 tests

test result: ok. 0 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
"""
CARGO_REAL = CARGO_ZERO.replace("running 0 tests\n\ntest result: ok. 0 passed; 0 failed; 0 ignored; 0 measured; 11 filtered",
                                "running 1 test\ntest validate::tests::rejects ... ok\n\n"
                                "test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 10 filtered")
CARGO_IGNORED_ONLY = ("running 1 test\ntest a ... ignored\n\n"
                      "test result: ok. 0 passed; 0 failed; 1 ignored; 0 measured; 0 filtered out; finished in 0.00s\n")
GO_ZERO = "?   \texample.com/app/a\t[no test files]\n?   \texample.com/app/b\t[no test files]\n"
GO_FILTERED = "testing: warning: no tests to run\nPASS\nok  \texample.com/app/a\t0.002s [no tests to run]\n"
GO_REAL = "?   \texample.com/app/a\t[no test files]\nok  \texample.com/app/b\t0.004s\n"


class TestZeroTestsProveNothing(unittest.TestCase):
    """F02: a run that selected no test confirms nothing, whatever the runner calls it."""

    def test_cargo_with_no_test_in_any_binary_proves_nothing_over_the_whole_output(self):
        self.assertTrue(verify.selected_no_tests(CARGO_ZERO))
        # The signal sits after many lines of compiler output, far past a 20-line head.
        noisy = "\n".join("   Compiling crate%d v0.1.0" % i for i in range(60)) + "\n" + CARGO_ZERO
        self.assertTrue(verify.selected_no_tests(noisy))

    def test_cargo_that_ran_one_test_anywhere_proved_something(self):
        self.assertFalse(verify.selected_no_tests(CARGO_REAL))

    def test_cargo_with_only_ignored_tests_proves_nothing(self):
        self.assertTrue(verify.selected_no_tests(CARGO_IGNORED_ONLY))

    def test_go_without_test_files_or_with_a_filter_matching_nothing_proves_nothing(self):
        self.assertTrue(verify.selected_no_tests(GO_ZERO))
        self.assertTrue(verify.selected_no_tests(GO_FILTERED))

    def test_go_where_one_package_ran_tests_proved_something(self):
        self.assertFalse(verify.selected_no_tests(GO_REAL))

    def test_an_unknown_runner_and_empty_output_are_not_judged(self):
        for text in ("", "all good\n", "1 passed\n", "running tests soon\n", None):
            self.assertFalse(verify.selected_no_tests(text), text)

    def plan(self, command):
        tasks = [{"id": "T1", "verifications": [], "verificationRaw": "`%s`" % command,
                  "verification": "`%s`" % command}]
        with tempfile.TemporaryDirectory() as root:
            return verify.verify_plan(root, tasks)["results"]["T1"]

    def test_verify_plan_marks_a_zero_test_cargo_target_proves_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = os.path.join(tmp, "out.txt")
            with open(sample, "w", encoding="utf-8") as fh:
                fh.write(CARGO_ZERO)
            result = self.plan("cat %s" % sample)
        self.assertEqual(result["outcome"], "proves_nothing", result)
        self.assertTrue(result["provesNothing"])
        self.assertIn("no tests", result["reason"])

    def test_verify_plan_keeps_a_cargo_run_that_ran_a_test_usable(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = os.path.join(tmp, "out.txt")
            with open(sample, "w", encoding="utf-8") as fh:
                fh.write(CARGO_REAL)
            result = self.plan("cat %s" % sample)
        self.assertEqual(result["outcome"], "ok", result)

    def test_verify_marks_a_testone_that_selected_nothing_inconclusive_not_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = os.path.join(tmp, "out.txt")
            with open(sample, "w", encoding="utf-8") as fh:
                fh.write(CARGO_ZERO)
            report = verify.verify_commands({"root": tmp, "commands": {"testOne": "cat %s #{target}" % sample}}, 30)
        self.assertEqual(report["results"]["testOne"]["outcome"], "inconclusive", report)

    def test_the_ship_driver_refuses_a_zero_test_verification_too(self):
        import ship  # noqa: PLC0415
        with tempfile.TemporaryDirectory() as tmp:
            sample = os.path.join(tmp, "out.txt")
            with open(sample, "w", encoding="utf-8") as fh:
                fh.write(CARGO_ZERO)
            result = {}
            code, why = ship.run_task_verification("cat %s" % sample, tmp, 30, result=result)
        self.assertEqual((code, why, result["outcome"]), (1, "the verification selected no tests", "proves_nothing"))

    def test_an_unknown_runner_exiting_zero_stays_ok(self):
        self.assertEqual(self.plan("echo whatever")["outcome"], "ok")

    def test_the_existing_pytest_signals_are_kept(self):
        self.assertEqual(self.plan("sh -c 'echo collected 0 items; exit 0'")["outcome"], "proves_nothing")
        self.assertEqual(self.plan("sh -c 'echo pytest; exit 5'")["outcome"], "proves_nothing")


PLAN = """# Change: c

- [ ] T001 reject blank chat
  - Repo: proj
  - Depends on: none
  - Paths: crates/schema/src/validate.rs
  - Verification: %s
  - Acceptance:
    - blank text is refused
"""


class TestBarePathNeedsPathSemantics(Repo):
    """F03: `cargo test crates/x.rs::name` is a name filter that matches nothing: the plan must say a command."""

    def findings(self, cfg, verification):
        self.config(**cfg)
        self.write("crates/schema/src/validate.rs", "fn f() {}\n")
        self.commit("base")
        return [f for f in plan_check.target_findings(PLAN % verification, self.root)]

    def test_a_bare_path_where_testone_is_a_name_filter_is_an_important_finding(self):
        found = self.findings({"stack": "rust", "commands": {"test": "cargo test", "testOne": "cargo test {target}"}},
                              "crates/schema/src/validate.rs::rejects_blank")
        self.assertEqual([(f["taskId"], f["severity"]) for f in found], [("T001", "IMPORTANT")], found)
        self.assertIn("backticked command", found[0]["text"])
        self.assertIn("cargo test {target}", found[0]["text"])

    def test_a_backticked_command_is_fine_in_that_stack(self):
        self.assertEqual(self.findings({"stack": "rust", "commands": {"test": "cargo test", "testOne": "cargo test {target}"}},
                                       "`cargo test -p schema rejects_blank`"), [])

    def test_python_and_node_keep_accepting_a_path(self):
        for stack in ("python", "node"):
            with self.subTest(stack=stack):
                self.assertEqual(self.findings({"stack": stack, "commands": {"test": "t", "testOne": "t {target}"}},
                                               "crates/schema/src/validate.rs"), [])

    def test_the_cli_reports_it_and_stays_exit_zero_under_gate(self):
        self.config(stack="rust", commands={"test": "cargo test", "testOne": "cargo test {target}"})
        self.write("crates/schema/src/validate.rs", "fn f() {}\n")
        self.write("tasks.md", PLAN % "crates/schema/src/validate.rs::rejects_blank")
        self.commit("base")
        res = self.rein("plan", "--plan", "tasks.md", "--root", self.root, "--gate")
        self.assertEqual(res.returncode, 0, res.stdout)
        severities = [(f["severity"], f["classId"]) for f in json.loads(res.stdout)["findings"]]
        self.assertIn(("IMPORTANT", "test target"), severities)


sys.path.insert(0, HERE)
from test_review_coverage import commit as _commit, write as _write  # noqa: E402
from test_status import Project, slot  # noqa: E402


class TestStatusNeedsTheRightLevel(Project):
    """F04: a pass stands only if tests ran at the level the project requires."""

    def verification(self):
        return self.collect()["verification"]

    def test_a_task_tier_pass_alone_is_partial_and_does_not_stand(self):
        self.log(tier="task")
        self.review()
        result = self.collect()
        self.assertEqual((result["verification"]["state"], result["verification"]["tier"]), ("partial", "task"))
        self.assertEqual((result["exit"], result["stands"]), (1, False))
        text = status.render(result)
        self.assertIn("task-tier only", text)
        self.assertIn("tier=task", text)

    def test_a_pass_whose_test_slot_was_skipped_is_no_tests_ran(self):
        self.log(tier="full", slots=[slot("skipped"), dict(slot(), slot="lint")])
        self.review()
        result = self.collect()
        self.assertEqual(result["verification"]["state"], "no_tests")
        self.assertEqual(result["exit"], 1)
        self.assertIn("no tests ran", status.render(result))

    def test_a_pass_with_no_test_slot_at_all_is_no_tests_ran(self):
        self.log(tier="full", slots=[dict(slot(), slot="lint")])
        self.assertEqual(self.verification()["state"], "no_tests")

    def test_a_later_task_gate_does_not_hide_the_full_pass_on_the_same_tree(self):
        now = time.time()
        self.log(tier="full", at=now - 5)
        self.log(tier="task", slots=[slot("skipped")], at=now)
        self.review()
        result = self.collect()
        self.assertEqual((result["verification"]["state"], result["verification"]["tier"]), ("passed", "full"))
        self.assertEqual(result["exit"], 0)

    def test_a_task_pass_after_a_full_red_does_not_clear_it(self):
        now = time.time()
        self.log(tier="full", exit=1, slots=[slot("failed")], at=now - 5)
        self.log(tier="task", at=now)
        self.assertEqual(self.verification()["state"], "partial")

    def test_a_task_red_after_a_full_pass_still_fails(self):
        now = time.time()
        self.log(tier="full", at=now - 5)
        self.log(tier="task", exit=1, slots=[slot("failed")], at=now)
        self.assertEqual(self.verification()["state"], "failed")

    def test_every_non_task_tier_with_tests_run_stands(self):
        for tier in ("full", "release", "integration", "default", "task+full-suite"):
            with self.subTest(tier=tier):
                self.log(tier=tier, at=time.time())
                self.assertEqual(self.verification()["state"], "passed")
                shutil.rmtree(self.logs, ignore_errors=True)

    def test_a_deferred_task_pass_stays_deferred(self):
        self.log(tier="task", slots=[slot("skipped")], certificationOwns=["pnpm test"])
        self.assertEqual(self.verification()["state"], "deferred")


class TestStatusWithoutATestCommand(Project):
    """F06: nothing resolves as the test command: status cannot determine, exit 126 (what detect promises)."""

    def test_126_and_the_reason_names_the_key(self):
        os.remove(os.path.join(self.root, "flow.config.json"))
        _commit(self.root, "no config")
        self.log()
        proc = self.rein("status", self.root, "--change", "demo")
        self.assertEqual(proc.returncode, 126, proc.stdout)
        self.assertIn("commands.test", proc.stdout)
        self.assertIn("cannot determine", proc.stdout)

    def rein(self, *args):
        return subprocess.run([sys.executable, REIN, *args], capture_output=True, text=True,
                              env=dict(GIT_ENV, REIN_GATE_LOG_DIR=self.logs))


class TestReviewRequired(Project):
    """F05: `review.required` (risk | always | never), read by `rein status` only."""

    def with_config(self, **review):
        cfg = {"commands": {"test": "true"}}
        if review:
            cfg["review"] = review
        _write(self.root, "flow.config.json", json.dumps(cfg))
        _commit(self.root, "config")

    def plan(self, risk=""):
        _write(self.root, "tasks.md", "# Change\n- [ ] T001 first\n" + ("  - Risk: %s\n" % risk if risk else "")
               + "  - Verification: `true`\n")
        _commit(self.root, "plan")

    def test_no_plan_read_means_risk_is_unknown_so_the_review_is_still_required(self):
        self.log()
        result = self.collect()
        self.assertEqual((result["review"]["state"], result["review"]["required"]), ("missing", True))
        self.assertEqual((result["exit"], result["stands"]), (1, False))
        text = status.render(result)
        self.assertIn("no plan read: pass --change, or set review.required", text)
        self.assertNotIn("not required", text)

    def test_no_plan_read_with_a_current_approved_review_stands(self):
        self.log()
        self.review()
        self.assertEqual(self.collect()["exit"], 0)

    def test_no_plan_read_with_review_required_never_does_not_need_one(self):
        self.with_config(required="never")
        self.log()
        self.assertEqual(self.collect()["exit"], 0)

    def test_only_a_plan_that_was_read_and_declares_no_risk_relaxes_it(self):
        self.plan()
        self.log()
        result = self.collect()
        self.assertEqual((result["review"]["required"], result["exit"]), (False, 0))
        self.assertIn("not required (no declared risk)", status.render(result))

    def test_a_plan_without_risk_is_the_same(self):
        self.plan()
        self.log()
        self.assertEqual(self.collect()["exit"], 0)

    def test_a_declared_risk_requires_the_review(self):
        self.plan(risk="contract")
        self.log()
        result = self.collect()
        self.assertEqual((result["review"]["required"], result["exit"]), (True, 1))
        self.assertNotIn("not required", status.render(result))

    def test_always_requires_it_and_never_does_not(self):
        self.with_config(required="always")
        self.log()
        self.assertEqual(self.collect()["exit"], 1)
        self.with_config(required="never")
        self.plan(risk="money")
        self.log()
        result = self.collect()
        self.assertEqual(result["exit"], 0, result)
        self.assertIn("review.required: never", status.render(result))

    def test_an_existing_stale_or_unapproved_review_fails_even_when_not_required(self):
        self.plan()
        self.log()
        gate.record_review(self.root, "demo", "APPROVED", ["a.py", "tasks.md"], [], "rev", base="main")
        _write(self.root, "b.py", "# changed after approval\n")
        _commit(self.root, "late")
        self.log()
        self.assertEqual(self.collect()["review"]["state"], "stale")
        self.assertEqual(self.collect()["exit"], 1)

    def test_an_approved_review_still_stands_when_not_required(self):
        self.plan()
        self.log()
        gate.record_review(self.root, "demo", "APPROVED", ["a.py", "tasks.md"], [], "rev", base="main")
        self.assertEqual(self.collect()["exit"], 0)

    def test_a_bad_value_is_a_configuration_error_not_an_ignored_key(self):
        self.with_config(required="sometimes")
        self.log()
        result = self.collect()
        self.assertEqual(result["exit"], 126)
        self.assertIn("review.required", status.render(result))
        proc = subprocess.run([sys.executable, REIN, "context", self.root], capture_output=True, text=True,
                              env=dict(GIT_ENV, REIN_GATE_LOG_DIR=self.logs))
        self.assertIn("CONFIG ERROR: review.required", proc.stdout)

    def test_gate_does_not_read_the_key(self):
        self.with_config(required="sometimes")
        proc = subprocess.run([sys.executable, REIN, "gate", self.root, "--only=test"], capture_output=True,
                              text=True, env=dict(GIT_ENV, REIN_GATE_LOG_DIR=self.logs))
        self.assertEqual(proc.returncode, 0, proc.stdout)


def _command_table():
    from importlib.machinery import SourceFileLoader
    from importlib.util import module_from_spec, spec_from_loader
    loader = SourceFileLoader("rein_cli_for_help_test", REIN)
    module = module_from_spec(spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return sorted(module.COMMANDS)


class TestHelpNeverActs(Repo):
    """F10: `--help` / `-h` on any command prints its usage, exits 0 and writes nothing."""

    def setUp(self):
        super().setUp()
        self.config(commands={"test": "true"})
        self.write("a.py", "x\n")
        self.commit("base")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.env["HOME"] = self.home
        self.env["REIN_STATE_DIR"] = os.path.join(self.tmp, "state")

    def snap(self):
        out = self.snapshot()
        for base, _dirs, names in os.walk(self.home):
            for name in names:
                path = os.path.join(base, name)
                with open(path, "rb") as fh:
                    out[path] = fh.read()
        return out

    def test_every_command_in_the_table_only_prints_its_usage(self):
        before = self.snap()
        for name in _command_table():
            for flag in ("--help", "-h"):
                with self.subTest(command=name, flag=flag):
                    res = self.rein(name, flag)
                    self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                    self.assertIn(name, res.stdout + res.stderr)
                    self.assertEqual(self.snap(), before)

    def test_help_as_the_first_argument_of_a_subcommand_is_help(self):
        before = self.snap()
        for args in (("review", "--help"), ("quick", "-h"), ("gate", "--help"), ("verify", "-h")):
            with self.subTest(args=args):
                res = self.rein(*args)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertEqual(self.snap(), before)

    def test_a_command_prints_its_own_block_and_points_at_the_reference(self):
        out = self.rein("gate", "--help").stdout
        self.assertIn("rein gate", out)
        self.assertIn("--tier task --base", out)
        self.assertNotIn("rein ship <change>", out)
        self.assertIn("docs/reference.md", out)

    def test_help_is_recognised_only_as_the_first_argument_after_the_command(self):
        before = self.snap()
        for args in (("gate", "-h"), ("verify", "--help"), ("review", "--help")):
            self.assertEqual(self.rein(*args).stdout.startswith("usage:"), True, args)
        # free text that happens to contain the word is not a request for help: the command runs
        # (the help block points at the reference; a command's own usage error does not)
        res = self.rein("quick", "fix", "the", "-h", "flag", "--here")
        self.assertNotIn("docs/reference.md", res.stdout)
        res = self.rein("gate", self.root, "--only=test", "-h")
        self.assertNotIn("docs/reference.md", res.stdout)
        self.assertNotEqual(self.snap(), before)  # the gate ran and logged

    def test_the_global_help_and_a_real_run_are_unchanged(self):
        self.assertIn("Subcommands:", self.rein("--help").stdout)
        self.assertEqual(self.rein("context", self.root).returncode, 0)


class TestSmallMessages(Repo):
    """F09, F17, F19: the message says what is wrong and what to do."""

    def test_a_gate_with_no_test_command_says_the_stack_is_unknown_and_what_to_set(self):
        self.write("README.md", "x\n")
        self.commit("base")
        res = self.rein("gate", self.root)
        self.assertEqual(res.returncode, 126, res.stdout)
        self.assertIn("no test command", res.stdout)
        self.assertIn("commands.test", res.stdout)
        self.assertIn("flow.config.json", res.stdout)

    def test_verify_plan_does_not_claim_every_verification_can_prove_something_when_one_was_skipped(self):
        self.config(commands={"test": "true"})
        self.write("tasks.md", "# Change: c\n## Why\nx\n---\n- [ ] T001 a\n  - Verification: prose only\n"
                   "  - Acceptance:\n    - ok\n- [ ] T002 b\n  - Verification: `true`\n  - Acceptance:\n    - ok\n")
        self.commit("base")
        res = self.rein("verify", "--plan", self.root)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("every verification can prove something", res.stdout)
        self.assertIn("T001", res.stdout.split("NOT RUN")[-1] if "NOT RUN" in res.stdout else "")

    def test_verify_plan_keeps_the_claim_when_every_verification_ran(self):
        self.config(commands={"test": "true"})
        self.write("tasks.md", "# Change: c\n## Why\nx\n---\n- [ ] T002 b\n  - Verification: `true`\n"
                   "  - Acceptance:\n    - ok\n")
        self.commit("base")
        res = self.rein("verify", "--plan", self.root)
        self.assertIn("every verification can prove something", res.stdout)

    def test_an_unresolvable_base_names_the_ref(self):
        self.config(commands={"test": "true"})
        self.write("a.py", "x\n")
        self.commit("base")
        with self.assertRaises(gate.Undeterminable) as caught:
            gate.resolve_commit(self.root, "no-such-ref")
        self.assertIn("'no-such-ref'", str(caught.exception))
        self.assertNotIn("rev-parse", str(caught.exception))  # git's own (localized) words are not the message


class RemoteRepo(Repo):
    """A repo with an origin that publishes main, and a helper that branches a change off it."""

    def publish(self, *branches, head=""):
        origin = os.path.join(self.tmp, "origin.git")
        subprocess.run(["git", "init", "--bare", "-q", origin], check=True, capture_output=True)
        self.git("remote", "add", "origin", origin)
        for branch in branches:
            self.git("push", "-q", "origin", "HEAD:refs/heads/" + branch)
        if head:
            self.git("remote", "set-head", "origin", head)

    def change_branch(self):
        self.write("a.txt", "base\n")
        self.commit("base")
        self.publish("main")
        self.git("checkout", "-q", "-b", "ship/c1")
        self.write("a.txt", "change\n")
        self.commit("change")
        self.git("push", "-q", "origin", "ship/c1")


class TestTheChangesOwnBranchIsNeverTheIntegrationBranch(RemoteRepo):
    """Audit A1: with a remote and no origin/HEAD, `current` made a change "integrated" against itself."""

    def test_a_remote_without_a_default_head_is_unresolved_and_names_the_key(self):
        self.change_branch()
        decided = integration_ready.resolve_branch(self.root)
        self.assertEqual((decided["name"], decided["source"], decided["ref"]), ("", "unresolved", ""))
        self.assertIn("gate.integrationBranch", decided["reason"])

    def test_the_audit_repro_does_not_report_the_change_integrated_against_itself(self):
        self.change_branch()
        head = self.git("rev-parse", "HEAD")
        state, detail = delivery.repo_delivery(self.root, head, "", "c1", "implemented")
        self.assertEqual(state, "implemented", detail)
        self.assertIn("gate.integrationBranch", detail)

    def test_ship_does_not_accept_it_as_the_base(self):
        import ship  # noqa: PLC0415
        self.change_branch()
        ref, why = ship.default_base_ref(self.root)
        self.assertEqual(ref, "")
        self.assertIn("gate.integrationBranch", why)

    def test_the_remote_default_the_declared_key_and_no_remote_are_unchanged(self):
        self.write("a.txt", "base\n")
        self.commit("base")
        self.assertEqual(integration_ready.resolve_branch(self.root)["source"], "current")  # no remote at all
        self.publish("main", head="main")
        self.assertEqual(integration_ready.resolve_branch(self.root)["source"], "remote-default")
        self.git("remote", "remove", "origin")
        self.publish("main")
        self.config(gate={"integrationBranch": "main"})
        self.assertEqual(integration_ready.resolve_branch(self.root)["source"], "config")

    def test_a_linked_worktree_never_uses_its_own_branch_even_without_a_remote(self):
        self.write("a.txt", "base\n")
        self.commit("base")
        wt = os.path.join(self.tmp, "wt")
        self.git("worktree", "add", "-q", "-b", "ship/c1", wt)
        decided = integration_ready.resolve_branch(wt)
        self.assertEqual((decided["name"], decided["source"]), ("", "unresolved"))
        self.assertIn("gate.integrationBranch", decided["reason"])


class TestBriefIntegrationBranch(RemoteRepo):
    """Audit A3: with no branch from the caller the brief says what `resolve_branch` decides, or nothing."""

    def test_the_brief_is_filled_from_the_resolved_branch(self):
        self.write("a.txt", "x\n")
        self.commit("base")
        self.publish("main", head="main")
        facts = project_brief.gather(self.root)
        self.assertEqual(facts["integration"], "main")
        self.assertIn("remote", facts["integrationSource"])
        self.assertIn("Integration branch: main", project_brief.render(facts))

    def test_a_declared_integration_branch_beats_the_checked_out_one(self):
        self.write("a.txt", "x\n")
        self.commit("base")
        self.publish("main", "develop", head="main")
        self.config(gate={"integrationBranch": "release"})
        self.assertEqual(project_brief.gather(self.root)["integration"], "release")

    def test_an_ambiguous_or_unresolved_branch_leaves_the_line_out(self):
        self.change_branch()  # remote without a default head: unresolved
        facts = project_brief.gather(self.root)
        self.assertEqual(facts["integration"], "")
        self.assertNotIn("Integration branch", "\n".join(project_brief.render(facts)))
        self.git("remote", "set-head", "origin", "main")
        self.git("push", "-q", "origin", "HEAD:refs/heads/develop")
        self.git("fetch", "-q", "origin")
        self.assertEqual(integration_ready.resolve_branch(self.root)["source"], "ambiguous")
        self.assertEqual(project_brief.gather(self.root)["integration"], "")

    def test_the_callers_ref_still_wins(self):
        self.change_branch()
        facts = project_brief.gather(self.root, "origin/main", ref="origin/main", integration_source="Orca")
        self.assertEqual((facts["integration"], facts["integrationSource"]), ("origin/main", "Orca"))

    def test_the_worktree_base_branch_of_the_config_stays_the_last_resort(self):
        self.change_branch()
        self.config(worktree={"baseBranch": "main"})
        self.assertEqual(project_brief.gather(self.root)["integration"], "main")


class TestMalformedHeavyIsAConfigError(Repo):
    """Audit A4: `gate.heavy: 5` was silently ignored."""

    def test_the_value_is_validated_like_the_other_gate_keys(self):
        for bad in (5, {"a": 1}, [1], [""], True):
            with self.subTest(bad=bad):
                errors = gate_declared.errors({"gate": {"heavy": bad}})
                self.assertEqual(len(errors), 1, errors)
                self.assertIn("gate.heavy", errors[0])
        for good in ("make verify", ["make verify", "pnpm e2e"], []):
            with self.subTest(good=good):
                self.assertEqual(gate_declared.errors({"gate": {"heavy": good}}), [])

    def test_heavy_alone_does_not_turn_the_declared_machinery_on(self):
        self.assertFalse(gate_declared.read({"gate": {"heavy": ["make verify"]}})["declared"])

    def test_gate_refuses_with_126_and_names_the_key(self):
        self.config(commands={"test": "true"}, gate={"heavy": 5})
        self.commit("base")
        res = self.rein("gate", self.root, "--only=test")
        self.assertEqual(res.returncode, 126, res.stdout)
        self.assertIn("gate.heavy", res.stdout)
        doctor = self.rein("context", self.root)
        self.assertIn("CONFIG ERROR: gate.heavy", doctor.stdout)

    def test_a_valid_heavy_leaves_the_gate_as_it_was(self):
        self.config(commands={"test": "true"}, gate={"heavy": ["make verify"]})
        self.commit("base")
        res = self.rein("gate", self.root, "--only=test")
        self.assertEqual(res.returncode, 0, res.stdout)


class TestStatusRejectsUnknownOptions(Project):
    """Audit A5: `rein status --chnage demo` answered for the default change."""

    def run_status(self, *args):
        return subprocess.run([sys.executable, REIN, "status", self.root, *args], capture_output=True, text=True,
                              env=dict(GIT_ENV, REIN_GATE_LOG_DIR=self.logs))

    def test_a_misspelt_option_is_a_usage_error_and_nothing_else(self):
        self.log()
        before = self.snapshot()
        res = self.run_status("--chnage", "demo")
        self.assertEqual(res.returncode, 2, res.stdout)
        self.assertIn("--chnage", res.stdout + res.stderr)
        self.assertIn("usage", (res.stdout + res.stderr).lower())
        self.assertNotIn("verification", res.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_a_known_option_without_its_value_is_a_usage_error(self):
        for flag in ("--change", "--base", "--root"):
            with self.subTest(flag=flag):
                self.assertEqual(self.run_status(flag).returncode, 2)

    def test_the_documented_forms_still_work(self):
        self.log()
        for args in ((), ("--json",), ("--change", "demo"), ("--change=demo", "--base=main", "--json"),
                     ("--base", "main")):
            with self.subTest(args=args):
                self.assertIn(self.run_status(*args).returncode, (0, 1), args)


class TestGateAndStatusSeeZeroTests(Repo):
    """R1: the gate's test slot and `rein status` must not count a run that ran no test as a pass."""

    def project(self, sample):
        self.write("out.txt", sample)
        self.config(commands={"test": "cat out.txt"})
        self.commit("base")

    def gate(self, *extra):
        res = self.rein("gate", self.root, "--only=test", "--no-cache", "--json", *extra)
        return res.returncode, json.loads(res.stdout)

    def test_a_cargo_run_with_no_test_is_not_a_pass(self):
        self.project(CARGO_ZERO)
        code, payload = self.gate()
        slot = payload["report"]["results"]["test"]
        self.assertEqual((code, slot["outcome"], slot["zeroTests"], slot["zeroRunner"]),
                         (1, "proves_nothing", True, "cargo"), payload)
        self.assertIn("the test command ran no tests", payload["decision"]["reason"])
        text = self.rein("gate", self.root, "--only=test", "--no-cache").stdout
        self.assertIn("the test command ran no tests", text)

    def test_a_go_run_with_no_test_is_not_a_pass(self):
        self.project(GO_ZERO)
        code, payload = self.gate()
        test = payload["report"]["results"]["test"]
        self.assertEqual((code, test["zeroTests"], test["zeroRunner"]), (1, True, "go"))

    def test_a_cargo_run_that_ran_a_test_still_passes(self):
        self.project(CARGO_REAL)
        code, payload = self.gate()
        self.assertEqual(code, 0, payload)
        self.assertIs(payload["report"]["results"]["test"]["zeroTests"], False)

    def test_the_gate_exit_for_jest_and_pytest_style_zero_tests_is_unchanged_but_the_fact_is_recorded(self):
        for sample in ("No tests found, exiting with code 0\n", "collected 0 items\n"):
            with self.subTest(sample=sample):
                self.project(sample)
                code, payload = self.gate()
                self.assertEqual(code, 0, payload)  # --passWithNoTests must not turn red
                test = payload["report"]["results"]["test"]
                self.assertEqual((test["zeroTests"], test["zeroRunner"]), (True, "other"))

    def test_an_unknown_runner_that_exits_zero_is_a_pass_and_the_fact_is_false(self):
        self.project("all fine\n")
        code, payload = self.gate()
        self.assertEqual(code, 0)
        self.assertIs(payload["report"]["results"]["test"]["zeroTests"], False)

    def test_a_warning_that_says_not_found_is_not_a_zero_test_run(self):
        self.project("warning: optional plugin not found: foo\n12 passed\n")
        code, payload = self.gate()
        self.assertEqual(code, 0, payload)
        self.assertIs(payload["report"]["results"]["test"]["zeroTests"], False)
        result = json.loads(self.rein("status", self.root, "--json").stdout)
        self.assertEqual(result["verification"]["state"], "passed")

    def test_other_phrasings_in_a_real_run_are_not_a_zero_test_run(self):
        for sample in ("note: no tests found for module x, skipping it\n3 passed\n",
                       "no tests ran against the stale snapshot, rebuilt\n3 passed\n"):
            with self.subTest(sample=sample):
                self.project(sample)
                self.assertIs(self.gate()[1]["report"]["results"]["test"]["zeroTests"], False)

    def test_the_summary_lines_of_pytest_jest_and_vitest_are_still_read(self):
        for sample in ("============ no tests ran in 0.01s ============\n", "No test files found, exiting with code 0\n",
                       "collected 0 items\n"):
            with self.subTest(sample=sample):
                self.project(sample)
                self.assertIs(self.gate()[1]["report"]["results"]["test"]["zeroTests"], True)

    def test_verify_plan_keeps_its_own_phrase_reading(self):
        import verify
        self.assertTrue(verify._looks_like_synthetic_target_noise("ERROR: file or directory not found: x.py"))

    def test_status_does_not_stand_on_a_green_gate_that_ran_no_tests(self):
        self.project("No tests found, exiting with code 0\n")
        self.assertEqual(self.gate()[0], 0)
        res = self.rein("status", self.root, "--json")
        result = json.loads(res.stdout)
        self.assertEqual((result["verification"]["state"], res.returncode), ("no_tests", 1), result)
        self.assertIn("no tests ran", self.rein("status", self.root).stdout)

    def test_status_still_stands_on_a_gate_that_ran_tests(self):
        self.project("all fine\n")
        self.gate()
        result = json.loads(self.rein("status", self.root, "--json").stdout)
        self.assertEqual(result["verification"]["state"], "passed")


class TestStatusLevelFromZeroTestsFact(Project):
    def test_a_full_tier_entry_whose_test_slot_ran_no_tests_is_no_tests_ran_for_every_runner(self):
        for runner in ("cargo", "go", "other"):
            with self.subTest(runner=runner):
                self.log(tier="full", slots=[slot(zeroTests=True, zeroRunner=runner)], at=time.time())
                self.assertEqual(self.collect()["verification"]["state"], "no_tests")
                shutil.rmtree(self.logs, ignore_errors=True)

    def test_an_entry_written_before_zero_test_recording_is_not_attributable_and_never_exit_0(self):
        old = {"slot": "test", "outcome": "ok", "exitCode": 0}  # no `zeroTests` key at all
        self.log(tier="full", slots=[old], at=time.time())
        result = self.collect()
        self.assertNotEqual(result["verification"]["state"], "passed")
        self.assertIn("not attributable", result["verification"]["reason"])
        self.assertEqual(result["exit"], 1)

    def test_an_entry_that_says_a_test_ran_stands(self):
        self.log(tier="full", slots=[slot(zeroTests=False)], at=time.time())
        self.assertEqual(self.collect()["verification"]["state"], "passed")


class TestAZeroTestPassIsNeverServedFromTheCache(Repo):
    """C1: a cargo/go zero-test "pass" cached by the code before the rule must miss."""

    def test_an_entry_stored_under_the_old_key_is_not_reused(self):
        import gate_cache
        self.write("out.txt", CARGO_ZERO)
        self.config(commands={"test": "cat out.txt"})
        self.commit("base")
        old_cache = os.environ.get("REIN_CACHE_DIR")
        os.environ["REIN_CACHE_DIR"] = os.path.join(self.tmp, "cache")
        self.addCleanup(lambda: os.environ.pop("REIN_CACHE_DIR", None) if old_cache is None
                        else os.environ.__setitem__("REIN_CACHE_DIR", old_cache))
        old_key = gate_cache.key(self.root, gate_cache.tree_state(self.root), "test", "cat out.txt", {})
        gate_cache.put(self.root, old_key, {"slot": "test", "command": "cat out.txt", "invocable": True,
                                            "outcome": "ok", "exitCode": 0, "outputHead": ["running 0 tests"],
                                            "elapsedMs": 5, "error": ""})
        res = self.rein("gate", self.root, "--only=test", "--json")
        payload = json.loads(res.stdout)
        self.assertNotIn("cached", payload["report"]["results"]["test"], payload)
        self.assertEqual(res.returncode, 1, res.stdout)

    def test_a_pass_stored_now_is_reused(self):
        self.write("out.txt", CARGO_REAL)
        self.config(commands={"test": "cat out.txt"})
        self.commit("base")
        self.rein("gate", self.root, "--only=test", "--json")
        second = json.loads(self.rein("gate", self.root, "--only=test", "--json").stdout)
        self.assertTrue(second["report"]["results"]["test"].get("cached"), second)


if __name__ == "__main__":
    unittest.main()
