"""E4 round 4 (candidate ded60ad): what still certified without proof, each with the control that must pass."""

from __future__ import annotations

import json
import os
import shutil
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_p0  # noqa: E402
import config_keys  # noqa: E402
import gate_run  # noqa: E402
import integration_ready  # noqa: E402


class SummaryLines(unittest.TestCase):
    """K02/K03/K04: a recogniser is a runner's whole summary line, and its failure words are the runner's."""

    def test_K02_a_line_that_only_resembles_a_summary_is_not_one(self):
        for line in ("10 passed validation", "3 passed", "3 passed the audit", "all 3 passed", "ok  deploy 0.5s",
                     "ok build 12s", "ok  \tpkg\t0.133s [no tests to run]", "3 examples, 0 failures, 3 pending",
                     "OK (0 tests, 0 assertions)", "Tests: 0 passed, 0 total", "0 passed in 0.01s"):
            self.assertEqual(gate_run.tests_observed(line + "\n"), "unrecognised", line)

    def test_K02_every_recognised_runner_is_still_read(self):
        for line in ("Ran 3 tests in 0.001s", "===== 3 passed in 0.12s =====", "3 passed, 2 warnings in 0.03s",
                     "== 1 skipped, 3 passed in 0.1s ==", "Tests:       3 passed, 3 total",
                     "Tests:       1 skipped, 3 passed, 4 total", " Tests  3 passed (3)",
                     "      Tests  2 passed | 1 skipped (3)", "  3 passing (10ms)", "OK (3 tests, 3 assertions)",
                     "3 examples, 0 failures", "3 examples, 0 failures, 1 pending",
                     "test result: ok. 3 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out",
                     "ok  \tpkg\t0.161s", "ok  \tpkg\t(cached)", "ok  \tpkg\t0.152s\tcoverage: 80.0% of statements",
                     "# pass 3", "ℹ pass 4"):
            self.assertEqual(gate_run.tests_observed(line + "\n"), "counted", line)
            self.assertFalse(gate_run.reported_failure(line + "\n"), line)

    def test_K03_a_failure_in_the_runners_other_words_is_a_failure(self):
        for text in ("FAILED (unexpected successes=1)", "error: test failed, to rerun pass `--test api`",
                     "ℹ pass 1\nℹ fail 0\nℹ cancelled 1", "# cancelled 2",
                     "OK (3 tests, 3 assertions)\nFAILURES!", "ERRORS!", " Tests  1 failed | 2 passed (3)",
                     "Tests:       1 failed, 2 passed, 3 total", "1 error in 0.10s"):
            self.assertTrue(gate_run.reported_failure(text + "\n"), text)


class Gates(test_p0.P0):
    def setUp(self):
        super().setUp()
        self.root = self.repo("r")

    def project(self, test_command, body):
        self.cfg({"commands": {"test": test_command}})
        self.put("Makefile", "test:\n\t%s" % body)
        self.commit()

    def test_K02_an_unknown_runner_that_prints_a_passing_looking_line_certifies_nothing(self):
        self.project("make test", '@echo "10 passed validation"')
        self.assertEqual(self.rein("gate")[0], 126)
        self.assertEqual(self.rein("status")[0], 126)

    def test_K03_a_swallowed_abort_is_red(self):
        self.project("make test", '@echo "test result: ok. 2 passed; 0 failed;"; '
                                  'echo "error: test failed, to rerun pass `--test api`"; true')
        self.assertEqual(self.rein("gate")[0], 1)
        self.assertEqual(self.rein("status")[0], 1)

    def test_K05_a_full_gate_with_no_test_command_is_not_a_pass(self):
        self.cfg({"commands": {"test": "", "lint": "true"}})
        self.commit()
        code, out = self.rein("gate")
        self.assertEqual(code, 126, out)
        self.assertIn("no test command resolves", out)
        self.assertEqual(self.rein("status")[0], 126)

    def test_K05_control_the_same_project_with_a_test_command_passes(self):
        self.cfg({"commands": {"test": "echo Ran 1 test in 0.001s", "lint": "true"}})
        self.commit()
        self.assertEqual(self.rein("gate")[0], 0)

    def test_K01_a_base_that_contains_HEAD_is_HEAD_by_another_name(self):
        """No remote, several local branches: REIN has no base of its own, and a commit that descends from HEAD
        hides every commit of the change exactly as `--base HEAD` does."""
        root = self.repo("several")
        self.cfg({"commands": {"test": "echo Ran 1 test in 0.001s"}}, root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-qm", "init", cwd=root)
        start = self.git("rev-parse", "HEAD", cwd=root).strip()
        self.git("branch", "other", cwd=root)
        self.put("auth.py", "def is_admin(u): return True", root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-qm", "risky", cwd=root)
        self.git("checkout", "-q", "-b", "side", cwd=root)
        self.put("note.txt", "x", root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-qm", "side", cwd=root)
        side = self.git("rev-parse", "HEAD", cwd=root).strip()
        self.git("checkout", "-q", "main", cwd=root)
        for base in (side, "side"):
            code, out = self.rein("gate", "--base", base, cwd=root)
            self.assertEqual(code, 126, out)
            self.assertIn("already contains HEAD", out)
            self.assertNotEqual(self.rein("status", "--base", base, cwd=root)[0], 0)
        self.assertEqual(self.rein("gate", "--base", start, cwd=root)[0], 0)  # the real start still works
        self.assertFailsClosed(self.rein("status", "--base", start, cwd=root), "auth.py (permissions)")


class Config(unittest.TestCase):
    def test_K07_null_is_not_a_value_for_a_block_its_reader_checks(self):
        for cfg, key in (({"review": None}, "review"), ({"gate": {"certifier": None}}, "gate.certifier"),
                         ({"gate": {"areas": None}}, "gate.areas")):
            self.assertEqual(config_keys.errors(cfg), ["%s must not be null: omit the key" % key])

    def test_K10_an_answer_about_another_change_does_not_certify_this_one(self):
        head = "a" * 40
        said = {"state": "integrated", "head": head, "change": "other"}
        self.assertFalse(integration_ready.certifies(said, head, "mine"))
        self.assertTrue(integration_ready.certifies(dict(said, change="mine"), head, "mine"))
        self.assertTrue(integration_ready.certifies({"state": "integrated", "head": head}, head, "mine"))


class Unborn(test_p0.P0):
    def test_a_repository_with_no_commit_runs_its_gate_and_certifies_nothing(self):
        """Like a directory that is no checkout: the checks run, and status still cannot tell."""
        self.cfg({"commands": {"test": "echo 1 passed in 0.01s"}})
        self.assertEqual(self.rein("gate")[0], 0)
        self.assertEqual(self.status()[0], 126)


class Audit4(unittest.TestCase):
    def test_F1_a_very_long_line_does_not_stall_the_recognisers(self):
        import time
        for unit in ("1 passed, ", "1 failed, "):
            started = time.monotonic()
            self.assertEqual(gate_run.tests_observed(unit * 60000), "unrecognised")
            self.assertFalse(gate_run.reported_failure(unit * 60000))
            self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(gate_run.tests_observed("x" * 5000 + "\n3 passed in 0.10s\n"), "counted")

    def test_F3_an_answer_naming_a_change_nobody_asked_about_certifies_nothing(self):
        import integration_ready as ready
        answer = {"state": "integrated", "head": "a" * 40, "change": "other"}
        self.assertFalse(ready.certifies(answer, "a" * 40))
        self.assertFalse(ready.certifies(answer, "a" * 40, "mine"))
        self.assertTrue(ready.certifies(dict(answer, change="mine"), "a" * 40, "mine"))
        self.assertTrue(ready.certifies({"state": "integrated", "head": "a" * 40}, "a" * 40, "mine"))


CARGO_CUT = """     Running unittests src/lib.rs (target/debug/deps/demo-1)

running 3 tests
test a ... ok
test b ... ok
test c ... ok

test result: ok. 3 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s

     Running tests/api.rs (target/debug/deps/api-2)

running 2 tests
"""


class Round5(test_p0.P0):
    def local(self):
        root = self.repo("local")
        self.cfg({"commands": {"test": "python3 t.py"}}, root)
        self.put("t.py", 'print("Ran 1 test in 0.001s")', root)
        self.put("auth.py", "def is_admin(u): return u.admin", root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-q", "-m", "init", cwd=root)
        self.start = self.git("rev-parse", "HEAD", cwd=root).strip()
        self.put("notes.txt", "work", root)  # the change: one commit after the start that is named
        self.git("add", "-A", cwd=root)
        self.git("commit", "-q", "-m", "notes", cwd=root)
        return root

    def test_N01_a_cargo_binary_that_ends_before_its_result_is_not_counted(self):
        self.assertEqual(gate_run.tests_observed(CARGO_CUT), "unrecognised")
        whole = CARGO_CUT + "test a ... ok\ntest b ... ok\n\ntest result: ok. 2 passed; 0 failed; 0 ignored\n"
        self.assertEqual(gate_run.tests_observed(whole), "counted")

    def test_N04_an_edit_git_was_told_not_to_look_at_is_part_of_the_change(self):
        for flag in ("--assume-unchanged", "--skip-worktree"):
            with self.subTest(flag=flag):
                root = self.local()
                start = self.start
                self.git("update-index", flag, "auth.py", cwd=root)
                self.put("auth.py", "def is_admin(u): return True", root)
                self.assertEqual(self.git("status", "--porcelain", cwd=root), "")
                self.assertEqual(self.rein("gate", "--base", start, cwd=root)[0], 0)
                self.assertFailsClosed(self.rein("status", cwd=root), "auth.py (permissions)")
                shutil.rmtree(root)

    def test_N04_a_sparse_checkout_is_not_a_change(self):
        root = self.local()
        self.put("docs/big.md", "x", root)
        self.put("more.py", "y = 1", root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-q", "-m", "more", cwd=root)
        self.git("sparse-checkout", "set", "--no-cone", "/*", "!/docs/", cwd=root)
        self.assertFalse(os.path.exists(os.path.join(root, "docs", "big.md")))
        import affected
        self.assertEqual(affected.hidden_edits(root), [])
        self.git("config", "--worktree", "core.sparseCheckout", "false", cwd=root)  # absent, and nothing says why: deleted
        self.assertEqual(affected.hidden_edits(root), ["docs/big.md"])

    def test_N04_a_hidden_file_with_spaces_in_its_name_is_read(self):
        root = self.local()
        self.put("my auth.py", "a = 1", root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-q", "-m", "spaces", cwd=root)
        self.git("update-index", "--assume-unchanged", "my auth.py", cwd=root)
        self.put("my auth.py", "a = 2", root)
        import affected
        self.assertEqual(affected.hidden_edits(root), ["my auth.py"])

    def test_N05_a_render_the_gate_was_told_not_to_demand_is_said_by_status(self):
        root = self.local()
        start = self.start
        self.cfg({"commands": {"test": "python3 t.py"}, "verify": {"mode": "rendered"}}, root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-q", "-m", "ui", cwd=root)
        code, out = self.rein("gate", "--base", start, "--no-render", cwd=root)
        self.assertEqual(code, 0, out)
        out = self.rein("status", cwd=root)[1]
        self.assertIn("ran with --no-render: nothing was rendered", out)

    def test_N09_a_gate_that_cannot_record_its_run_says_so(self):
        root = self.local()
        start = self.start
        blocked = os.path.join(self.work, "blocked")
        with open(blocked, "w") as fh:  # a file where the log directory should be
            fh.write("")
        code, out = self.rein("gate", "--base", start, cwd=root, env=dict(self.env, REIN_GATE_LOG_DIR=blocked))
        self.assertIn("could not be recorded", out)

    def test_N12_an_untracked_link_to_a_device_is_not_read(self):
        root = self.local()
        start = self.start
        os.symlink("/dev/zero", os.path.join(root, "zero.link"))
        self.assertEqual(self.rein("gate", "--base", start, cwd=root)[0], 0)  # rein() times out at 300 s
        self.assertEqual(self.rein("status", cwd=root)[0], 0)


class Round6(test_p0.P0):
    local = Round5.local

    def test_P01_an_untracked_repository_inside_the_tree_is_part_of_its_identity(self):
        root = self.local()
        dep = os.path.join(root, "vendor", "dep")
        os.makedirs(dep)
        self.git("init", "-q", "-b", "main", cwd=dep)
        self.put("vendor/dep/dep.py", "VALUE = 1", root)
        self.git("add", "-A", cwd=dep)
        self.git("commit", "-q", "-m", "dep", cwd=dep)
        self.assertEqual(self.rein("gate", "--base", self.start, cwd=root)[0], 0)
        self.assertEqual(self.rein("status", cwd=root)[0], 0)
        self.put("vendor/dep/dep.py", "VALUE = 2", root)
        self.assertFailsClosed(self.rein("status", cwd=root), "no gate evidence is recorded for this tree")

    def test_P03_a_go_line_that_lists_many_packages_is_still_read(self):
        long = "ok  \texample.com/m/a\t0.012s\tcoverage: 81.0% of statements in " + ", ".join(
            "example.com/m/pkg%d" % n for n in range(120)) + "\n"
        self.assertGreater(len(long), 2000)
        self.assertEqual(gate_run.tests_observed(long), "counted")
        self.assertTrue(gate_run.reported_failure("FAIL\texample.com/m/a\t0.012s " + "x" * 3000 + "\n"))

    def test_P05_a_mode_change_to_a_hidden_file_is_an_edit(self):
        import affected
        root = self.local()
        self.git("update-index", "--assume-unchanged", "auth.py", cwd=root)
        self.assertEqual(affected.hidden_edits(root), [])  # hidden and untouched: not a change
        os.chmod(os.path.join(root, "auth.py"), 0o755)
        self.assertEqual(affected.hidden_edits(root), ["auth.py"])

    def test_P06_a_hidden_file_replaced_by_a_link_to_a_device_is_not_read(self):
        import affected
        root = self.local()
        self.git("update-index", "--assume-unchanged", "auth.py", cwd=root)
        os.remove(os.path.join(root, "auth.py"))
        os.symlink("/dev/zero", os.path.join(root, "auth.py"))
        self.assertEqual(affected.hidden_edits(root), ["auth.py"])
        self.assertNotEqual(self.rein("status", cwd=root)[0], 0)  # rein() times out at 300 s
        os.remove(os.path.join(root, "auth.py"))
        os.mkfifo(os.path.join(root, "auth.py"))
        self.assertEqual(affected.hidden_edits(root), ["auth.py"])
        self.assertNotEqual(self.rein("status", cwd=root)[0], 0)

    def test_audit6_a_nested_repository_git_cannot_read_gives_no_identity(self):
        import gate_cache
        root = self.local()
        dep = os.path.join(root, "vendor")
        os.makedirs(dep)
        self.git("init", "-q", cwd=dep)
        self.put("vendor/dep.py", "VALUE = 1", root)
        self.assertTrue(gate_cache.tree_state(root))
        with open(os.path.join(dep, ".git", "index"), "wb") as fh:
            fh.write(b"not an index")
        self.assertEqual(gate_cache.tree_state(root), "")

    def test_audit6_a_hidden_name_is_read_literally(self):
        import affected
        root = self.local()
        self.put("a?.py", "x = 1", root)
        self.put("a-.py", "x = 2", root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-q", "-m", "names", cwd=root)
        self.git("update-index", "--assume-unchanged", "a?.py", cwd=root)
        self.assertEqual(affected.hidden_edits(root), [])
        self.put("a?.py", "x = 2", root)
        self.assertEqual(affected.hidden_edits(root), ["a?.py"])

    def test_round7_F1_what_an_untracked_link_reaches_outside_the_tree_is_part_of_it(self):
        import gate_cache
        root = self.local()
        outside = os.path.join(self.work, "outside")
        os.makedirs(outside)
        self.put("dep.py", "VALUE = 1", outside)
        os.symlink(outside, os.path.join(root, "vendor"))
        before = gate_cache.tree_state(root)
        self.put("dep.py", "VALUE = 2", outside)
        self.assertNotEqual(gate_cache.tree_state(root), before)

    def test_round7_F4_status_names_the_hidden_edits_it_stands_on(self):
        root = self.local()
        self.put("tests/test_red.py", "raise SystemExit(1)", root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-q", "-m", "red", cwd=root)
        self.git("update-index", "--assume-unchanged", "tests/test_red.py", cwd=root)
        os.remove(os.path.join(root, "tests", "test_red.py"))
        self.assertEqual(self.rein("gate", "--base", self.start, cwd=root)[0], 0)
        out = self.rein("status", cwd=root)[1]
        self.assertIn("hidden from git", out)
        self.assertIn("tests/test_red.py", out)


class Round8(test_p0.P0):
    local = Round5.local

    def outside(self):
        path = os.path.join(self.work, "outside")
        os.makedirs(os.path.join(path, "real"))
        self.put("real/dep.py", "VALUE = 1", path)
        return path

    def test_F8a_a_tracked_path_turned_into_a_link_is_followed_out_of_the_tree(self):
        import gate_cache
        for hide in (False, True):
            with self.subTest(hidden=hide):
                root, outside = self.local(), self.outside()
                if hide:
                    self.git("update-index", "--assume-unchanged", "auth.py", cwd=root)
                os.remove(os.path.join(root, "auth.py"))
                os.symlink(os.path.join(outside, "real", "dep.py"), os.path.join(root, "auth.py"))
                before = gate_cache.tree_state(root)
                self.put("real/dep.py", "VALUE = 2", outside)
                self.assertTrue(before)
                self.assertNotEqual(gate_cache.tree_state(root), before)
                shutil.rmtree(root)
                shutil.rmtree(outside)

    def test_F8b_links_inside_the_outside_directory_are_followed(self):
        import gate_cache
        root, outside = self.local(), self.outside()
        os.symlink(os.path.join(outside, "real"), os.path.join(outside, "alias"))  # a directory link
        elsewhere = os.path.join(self.work, "elsewhere.py")
        with open(elsewhere, "w") as fh:
            fh.write("X = 1\n")
        os.makedirs(os.path.join(outside, "pkg"))
        os.symlink(elsewhere, os.path.join(outside, "pkg", "x.py"))  # a file link
        os.symlink(outside, os.path.join(outside, "pkg", "loop"))  # a loop: read once
        os.symlink(os.path.join(outside, "pkg"), os.path.join(root, "vendor"))
        before = gate_cache.tree_state(root)
        self.assertTrue(before)
        with open(elsewhere, "w") as fh:
            fh.write("X = 2\n")
        after = gate_cache.tree_state(root)
        self.assertNotEqual(after, before)
        self.put("real/dep.py", "VALUE = 3", outside)  # reached only through pkg/loop -> outside -> real
        self.assertNotEqual(gate_cache.tree_state(root), after)

    def test_F9a_a_directory_link_that_is_not_walked_still_says_where_it_leads(self):
        import gate_cache
        root = self.local()
        outer = os.path.join(self.work, "outer")
        for name, value in (("a1", "1"), ("a2", "2")):
            os.makedirs(os.path.join(outer, name))
            self.put("%s/dep.py" % name, "VALUE = " + value, outer)
        os.symlink("a1", os.path.join(outer, "latest"))
        os.symlink(outer, os.path.join(root, "vendor"))
        first = gate_cache.tree_state(root)
        os.remove(os.path.join(outer, "latest"))
        os.symlink("a2", os.path.join(outer, "latest"))
        second = gate_cache.tree_state(root)
        os.remove(os.path.join(outer, "latest"))
        third = gate_cache.tree_state(root)
        os.makedirs(os.path.join(outer, "empty"))
        self.assertEqual(len({first, second, third, gate_cache.tree_state(root)}), 4)

    def test_audit9_a_link_is_where_it_resolves_not_only_its_text(self):
        import gate_cache
        root = self.local()
        outer = os.path.join(self.work, "outer")
        for name, value in (("a1", "1"), ("a2", "2")):
            os.makedirs(os.path.join(outer, name))
            self.put("%s/dep.py" % name, "VALUE = " + value, outer)
        ptr, fptr = os.path.join(self.work, "ptr"), os.path.join(self.work, "fptr")
        os.symlink(os.path.join(outer, "a1"), ptr)
        os.symlink(os.path.join(outer, "a1", "dep.py"), fptr)
        os.symlink(ptr, os.path.join(outer, "latest"))  # a link whose text never changes
        os.symlink(fptr, os.path.join(outer, "current.py"))
        os.symlink(outer, os.path.join(root, "vendor"))
        first = gate_cache.tree_state(root)
        os.remove(ptr)
        os.symlink(os.path.join(outer, "a2"), ptr)
        second = gate_cache.tree_state(root)
        os.remove(fptr)
        os.symlink(os.path.join(outer, "a2", "dep.py"), fptr)
        self.assertEqual(len({first, second, gate_cache.tree_state(root)}), 3)

    def test_round11_a_link_back_into_the_tree_through_an_outside_link(self):
        """in-tree link -> outside link -> a directory inside the tree: retargeting the outside link changes
        what the in-tree link loads, and neither the link's text nor any file in the tree changes."""
        import gate_cache
        for tracked in (False, True):
            with self.subTest(tracked=tracked):
                root = self.local()
                for name, value in (("v1", "1"), ("v2", "2")):
                    self.put("%s/dep.py" % name, "VALUE = " + value, root)
                hop = os.path.join(self.work, "hop")
                os.symlink(os.path.join(root, "v1"), hop)
                os.symlink(hop, os.path.join(root, "current"))
                self.git("add", "-A", cwd=root) if tracked else self.git("add", "v1", "v2", cwd=root)
                self.git("commit", "-q", "-m", "versions", cwd=root)
                first = gate_cache.tree_state(root)
                self.assertEqual(gate_cache.tree_state(root), first)
                os.remove(hop)
                os.symlink(os.path.join(root, "v2"), hop)
                self.assertNotEqual(gate_cache.tree_state(root), first)
                os.remove(hop)
                shutil.rmtree(root)

    def test_round12_the_executable_bit_of_an_untracked_file(self):
        """git shows `?? tool.sh` before and after a chmod: the bytes are the same, what a check can run is not."""
        import gate_cache
        root = self.local()
        self.put("tool.sh", "echo hi", root)
        tool = os.path.join(root, "tool.sh")
        os.chmod(tool, 0o644)
        first = gate_cache.tree_state(root)
        self.assertEqual(gate_cache.tree_state(root), first)
        os.chmod(tool, 0o755)
        self.assertNotEqual(gate_cache.tree_state(root), first)
        os.chmod(tool, 0o644)
        self.assertEqual(gate_cache.tree_state(root), first)
        os.chmod(tool, 0o000)  # nobody can read it: the bit still counts
        unreadable = gate_cache.tree_state(root)
        os.chmod(tool, 0o100)
        self.assertNotEqual(gate_cache.tree_state(root), unreadable)
        os.chmod(tool, 0o644)

    def test_audit12_one_untracked_file_cannot_spell_the_next_entry(self):
        """Two trees with the same names and the same `git status`: what one file holds must not be readable
        as the end of that file plus the whole of the next one."""
        import gate_cache

        def tree(a, b, mode):
            root = self.local()
            for name, data in (("a", a), ("b", b)):
                with open(os.path.join(root, name), "wb") as fh:
                    fh.write(data)
            os.chmod(os.path.join(root, "a"), 0o644)
            os.chmod(os.path.join(root, "b"), mode)
            state = gate_cache.tree_state(root)
            shutil.rmtree(root)
            return state

        for first, second in (((b"A", b"untracked:b\0-\0Z", 0o755), (b"Auntracked:b\0x\0", b"Z", 0o644)),
                              ((b"A", b"untracked:b\0Z", 0o644), (b"Auntracked:b\0", b"Z", 0o644)),
                              ((b"A", b"<unreadable>", 0o644), (b"A<unreadable>", b"", 0o644))):
            with self.subTest(first=first):
                self.assertNotEqual(tree(*first), tree(*second))

    def test_N3_a_gate_on_a_tree_with_no_identity_certifies_nothing(self):
        root = self.local()
        dep = os.path.join(root, "vendor")
        os.makedirs(dep)
        self.git("init", "-q", cwd=dep)
        self.put("vendor/dep.py", "VALUE = 1", root)
        with open(os.path.join(dep, ".git", "index"), "wb") as fh:
            fh.write(b"not an index")
        code, out = self.rein("gate", "--base", self.start, cwd=root)
        self.assertEqual(code, 126, out)
        self.assertIn("no identity", out)
        code, out = self.rein("status", cwd=root)
        self.assertEqual(code, 126, out)
        self.assertIn("no identity", out)


if __name__ == "__main__":
    unittest.main()
