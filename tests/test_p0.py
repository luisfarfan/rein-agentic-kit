"""The P0 defects of REIN 2.5.2/3.0-lean, one test per reproduced instance (P0-REPRO.md, ids 1a..3e).

Each test drives the real CLI in a throwaway git repository with REIN's state isolated, and asserts that the
evidence model fails closed. Three instances are documented LIMITS, not holes, and are tested for what they now
promise: 1e (a silent success is red; non-empty output of an unknown runner counts as ran and says so), 2c
(ignored files are not part of a tree's identity, and nothing replays a stale pass) and 2f (the process
environment is not either; the pass is not replayed).

`REIN_P0_BIN` points the same tests at another checkout's `bin/rein` (to see them fail on 2.5.2).
"""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REIN = os.environ.get("REIN_P0_BIN") or os.path.join(ROOT, "plugins", "rein", "bin", "rein")
sys.path.insert(0, os.path.join(ROOT, "plugins", "rein", "lib"))
import gate_run  # noqa: E402

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}


class P0(unittest.TestCase):
    def setUp(self):
        self.work = os.path.realpath(tempfile.mkdtemp(prefix="p0-"))
        self.addCleanup(shutil.rmtree, self.work, True)
        # No bytecode: a fixture's check that imports a module would otherwise write `__pycache__` into the tree
        # it is gated on (a run that changes its own tree is `treeChanged`), or not, as the caller's shell has it.
        self.env = dict(os.environ, HOME=self.work, REIN_GATE_LOG_DIR=os.path.join(self.work, "logs"),
                        REIN_CACHE_DIR=os.path.join(self.work, "cache"), PYTHONDONTWRITEBYTECODE="1", **GIT_ENV)
        self.root = self.repo("repo")

    def repo(self, name):
        path = os.path.join(self.work, name)
        os.makedirs(path)
        self.git("init", "-q", "-b", "main", cwd=path)
        return path

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.root, env=self.env, capture_output=True, text=True,
                              check=True).stdout

    def put(self, name, text, root=None):
        path = os.path.join(root or self.root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")

    def cfg(self, config, root=None):
        self.put("flow.config.json", json.dumps(config), root)

    def commit(self, message="c", root=None):
        """Commit, and publish it when it is on main: the remote's main is what a change is compared with."""
        root = root or self.root
        self.git("add", "-A", cwd=root)
        self.git("commit", "-q", "-m", message, cwd=root)
        if self.git("rev-parse", "--abbrev-ref", "HEAD", cwd=root).strip() != "main":
            return
        origin = root + ".origin.git"
        if not os.path.isdir(origin):
            self.git("init", "-q", "--bare", origin, cwd=self.work)
            self.git("remote", "add", "origin", origin, cwd=root)
        self.git("push", "-q", "origin", "main", cwd=root)
        self.git("remote", "set-head", "origin", "main", cwd=root)

    def rein(self, *args, cwd=None, env=None):
        proc = subprocess.run([sys.executable, REIN, *args], cwd=cwd or self.root, capture_output=True, text=True,
                              env=env or self.env, timeout=300)
        return proc.returncode, proc.stdout + proc.stderr

    def status(self, *args, **kw):
        return self.rein("status", "--change", "demo", *args, **kw)

    def status_json(self, *args):
        code, out = self.rein("status", "--change", "demo", "--json", *args)
        return code, json.loads(out)

    def assertFailsClosed(self, result, text=""):
        code, out = result
        self.assertNotEqual(code, 0, out)
        self.assertIn(text, out)
        return out

    def base_and_risky_branch(self):
        """`main` holds the base; the work is a feature branch with an origin to compare with."""
        self.git("checkout", "-q", "-b", "feature")


class Partial(P0):
    def test_1a_a_subset_never_clears_a_red_check(self):
        self.cfg({"commands": {"lint": "false", "test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit()
        self.assertEqual(self.rein("gate")[0], 1)
        self.assertEqual(self.rein("gate", "--only", "test")[0], 0)
        out = self.assertFailsClosed(self.status(), "lint")
        self.assertIn("FAILED", out)

    def test_1b_the_integration_suite_cannot_be_left_out(self):
        self.cfg({"commands": {"test": "python3 t.py", "testIntegration": "false"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit()
        self.assertEqual(self.rein("gate", "--tier", "integration")[0], 2)  # the aliases are gone
        self.assertEqual(self.rein("gate", "--unit-only")[0], 2)
        self.assertEqual(self.status()[0], 1)
        self.assertEqual(self.rein("gate")[0], 1)  # the default gate runs testIntegration
        self.assertFailsClosed(self.status(), "testIntegration")

    def test_1c_always_run_and_matched_areas_are_required(self):
        self.cfg({"commands": {"test": "python3 t.py"}, "gate": {"alwaysRun": ["false # contract check"]}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit()
        self.assertEqual(self.rein("gate")[0], 1)
        self.assertEqual(self.rein("gate", "--only", "test")[0], 0)  # a subset: alwaysRun is not run
        self.assertFailsClosed(self.status(), "alwaysRun#1")

    def test_1c_a_matched_area_is_required_at_the_default_tier(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.cfg({"commands": {"test": "python3 t.py"}, "gate": {"areas": {"db/**": ["false # migration"]}}})
        self.put("db/m001.sql", "ALTER TABLE x;")
        self.commit("db")
        self.assertEqual(self.rein("gate", "--base", "HEAD~1")[0], 1)  # the area runs without --tier task
        self.assertFailsClosed(self.status("--base", "HEAD~1"), "areas:db/**#1")

    def test_1d_a_rerun_after_a_red_stands_and_says_so(self):
        flag = os.path.join(self.work, "flag")
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", "import os,sys\nf=%r\nif not os.path.exists(f):\n    open(f,'w').close()\n"
                         "    print('FAIL'); sys.exit(1)\nprint('1 passed in 0.01s')" % flag)
        self.commit()
        self.assertEqual(self.rein("gate")[0], 1)
        self.assertEqual(self.rein("gate")[0], 0)
        code, out = self.status()
        self.assertEqual(code, 0, out)
        self.assertIn("passed on a rerun after a red", out)
        _code, data = self.status_json()
        self.assertTrue([c for c in data["verification"]["checks"] if c.get("rerunAfterRed")])

    def test_1e_a_silent_test_command_is_red_and_an_unknown_runner_is_not_observed(self):
        self.cfg({"commands": {"test": "true"}})
        self.commit("silent")
        self.assertEqual(self.rein("gate")[0], 1)
        self.assertEqual(self.status()[0], 1)
        self.cfg({"commands": {"test": "echo done"}})
        self.commit("echo")
        code, out = self.rein("gate")
        self.assertEqual(code, 126, out)
        self.assertIn("tests not observed", out)
        code, out = self.status()
        self.assertEqual(code, 126, out)
        self.assertIn("TESTS NOT OBSERVED", out)

    def test_1e_a_run_that_selects_no_test_is_red(self):
        self.cfg({"commands": {"test": "python3 -m unittest discover -s nowhere -p 'x*.py'"}})
        self.commit()
        self.assertNotEqual(self.rein("gate")[0], 0)
        self.assertNotEqual(self.status()[0], 0)

    def test_C7_node_and_unittest_runs_of_zero_tests_are_red(self):
        """G02: `node --test` and unittest were "unrecognised runners", so zero tests passed."""
        for i, summary in enumerate(("# tests 0\\n# pass 0\\n", "\u2139 tests 0\\n\u2139 pass 0\\n",
                                     "Ran 0 tests in 0.000s\\n\\nOK\\n", "\\nNO TESTS RAN\\n")):
            with self.subTest(summary=summary):
                self.cfg({"commands": {"test": "printf '%s' # %d" % (summary, i)}})
                self.commit()
                code, out = self.rein("gate")
                self.assertEqual(code, 1, out)
                self.assertIn("ran no tests", out)
                self.assertFailsClosed(self.status(), "test")
        self.cfg({"commands": {"test": "printf '# tests 3\\n# pass 3\\n'"}})
        self.commit()
        self.assertEqual(self.rein("gate")[0], 0)
        code, out = self.status()
        self.assertEqual(code, 0, out)
        self.assertNotIn("unrecognised", out)

    def test_C7_a_full_verification_that_selects_no_test_proves_nothing(self):
        """G01: zero-test detection only looked at the `test` slot, so a filter that matched nothing passed."""
        for summary in ("testing: warning: no tests to run\\nPASS\\nok  \\texample.com/x\\t0.2s [no tests to run]\\n",
                        "running 0 tests\\n\\ntest result: ok. 0 passed; 0 failed; 0 ignored\\n",
                        "Ran 0 tests in 0.000s\\n", "# tests 0\\n", "collected 0 items\\n"):
            with self.subTest(summary=summary):
                self.cfg({"commands": {"test": "python3 t.py"}})
                self.put("t.py", 'print("1 passed in 0.01s")')
                self.put("tasks.md", "# Change\n- [ ] T001 x\n  - Verification [full]: `printf '%s'`" % summary)
                self.commit()
                code, out = self.rein("gate")
                self.assertEqual(code, 1, out)
                self.assertIn("full#1", out)
                self.assertFailsClosed(self.status(), "full#1")

    def test_C11_a_task_verification_command_is_required_by_the_gate_and_by_status(self):
        """G08: nothing in the native flow ran a task-tier `Verification:` command, so a red one stood."""
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.put("tasks.md", "# Change\n- [ ] T001 a\n  - Verification: `python3 -c \"raise SystemExit(1)\"`\n"
                             "- [ ] T002 b\n  - Verification: `python3 t.py`\n"
                             "- [ ] T003 c\n  - Verification: tests/test_x.py::test_a\n"
                             "- [x] T004 d\n  - Verification: `python3 t.py --again`")
        self.commit()
        code, out = self.rein("gate")
        self.assertEqual(code, 1, out)
        self.assertIn("verify#1", out)
        self.assertFailsClosed(self.status(), "verify#1")
        self.put("tasks.md", "# Change\n- [ ] T001 a\n  - Verification: `python3 t.py --one`\n"
                             "- [ ] T002 b\n  - Verification: `python3 t.py`\n"
                             "- [ ] T003 c\n  - Verification: tests/test_x.py::test_a\n"
                             "- [x] T004 d\n  - Verification: `python3 t.py --again`")
        self.commit()
        code, out = self.rein("gate", "--json")
        self.assertEqual(code, 0, out)
        # T002's command is the test check itself (not run twice); T003 is a target of it, not a command.
        self.assertEqual(json.loads(out)["report"]["order"], ["test", "verify#1", "verify#3"])
        code, data = self.status_json()
        self.assertEqual(code, 0, data)
        self.assertEqual([c["id"] for c in data["verification"]["checks"]], ["test", "verify#1", "verify#3"])
        self.assertEqual(self.rein("gate", "--only", "test")[0], 0)
        self.assertEqual(self.status()[0], 0)  # the earlier results on this tree still count

    def test_1f_a_plan_that_names_another_repo_is_not_judged_on_one_repo(self):
        api = self.repo("api")
        self.cfg({"commands": {"test": "false"}}, api)
        self.commit("init", api)
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.put("tasks.md", "# Change\n- [ ] T001 ui\n  - Repo: repo\n  - Verification [full]: `python3 t.py`\n"
                             "- [ ] T002 api\n  - Repo: api\n  - Verification [full]: `make e2e`")
        self.commit()
        self.assertEqual(self.rein("gate")[0], 0)
        code, out = self.status()
        self.assertEqual(code, 1, out)
        self.assertIn("api", out)
        code, out = self.status(api)  # both roots judged: api has no evidence, and its test is false
        self.assertEqual(code, 1, out)
        self.assertEqual(self.rein("gate", cwd=api)[0], 1)
        self.assertEqual(self.status(api)[0], 1)

    def test_1g_a_full_line_that_is_not_a_command_is_owed_and_blocks_the_plan(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.put("tasks.md", "# Change\n- [ ] T001 checkout\n"
                             "  - Verification [full]: run the e2e checkout suite against staging (make e2e)")
        self.commit()
        self.assertEqual(self.rein("gate")[0], 0)
        out = self.assertFailsClosed(self.status(), "OWED")
        code, plan = self.rein("plan", "--plan", "tasks.md", "--gate")
        self.assertEqual(code, 1, plan)
        findings = json.loads(plan)["findings"]
        self.assertTrue([f for f in findings if f["severity"] == "BLOCKING" and "[full]" in f["text"]], findings)


class TreeIdentity(P0):
    def test_2a_a_check_that_rewrites_the_tree_is_evidence_for_neither(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("src.py", 'VALUE = "GOOD"')
        self.put("t.py", 'import src\nassert src.VALUE == "GOOD"\nprint("1 passed in 0.01s")\n'
                         'open("src.py", "w").write(\'VALUE = "BAD"\\n\')')
        self.commit()
        code, out = self.rein("gate")
        self.assertEqual(code, 1, out)
        self.assertIn("src.py", out)
        self.assertFailsClosed(self.status())

    def test_2b_an_edit_by_another_process_during_the_run_is_not_attributed(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("src.py", 'VALUE = "GOOD"')
        self.put("t.py", 'import time\ntime.sleep(2)\nprint("1 passed in 0.01s")')
        self.commit()
        editor = threading.Timer(1.0, lambda: self.put("src.py", 'VALUE = "BAD"'))
        editor.start()
        code, out = self.rein("gate")
        editor.join()
        self.assertEqual(code, 1, out)
        self.assertIn("src.py", out)
        self.assertFailsClosed(self.status())

    def test_C6_an_edit_git_was_told_not_to_look_at_still_moves_the_tree(self):
        """A10: `git update-index --assume-unchanged/--skip-worktree` hid a tracked edit from the identity."""
        for flag in ("--assume-unchanged", "--skip-worktree"):
            with self.subTest(flag=flag):
                root = self.repo("r" + flag.strip("-"))
                self.cfg({"commands": {"test": "python3 t.py"}}, root)
                self.put("src.py", "x = 1", root)
                self.put("t.py", 'import src, sys\nprint("1 passed in 0.01s" if src.x == 1 else "FAIL")\nsys.exit(src.x != 1)', root)
                self.commit("init", root)
                self.put("note.txt", "work", root)
                self.assertEqual(self.rein("gate", cwd=root)[0], 0)
                self.assertEqual(self.rein("status", cwd=root)[0], 0)
                self.git("update-index", flag, "src.py", cwd=root)
                self.assertEqual(self.rein("gate", cwd=root)[0], 0)
                self.assertEqual(self.rein("status", cwd=root)[0], 0)
                self.put("src.py", "x = 2", root)
                self.assertEqual(self.git("status", "--porcelain", "src.py", cwd=root), "")
                self.assertFailsClosed(self.rein("status", cwd=root), "no gate evidence is recorded for this tree")

    def test_C6_a_tracked_file_under_dot_rein_is_part_of_the_tree(self):
        """A11: everything under `.rein/` was left out, tracked code included."""
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put(".rein/impl.py", "x = 1")
        self.put("t.py", 'import sys\nsys.path.insert(0, ".rein")\nimport impl\n'
                         'print("1 passed in 0.01s" if impl.x == 1 else "FAIL")\nsys.exit(impl.x != 1)')
        self.commit("init")
        self.put("note.txt", "work")
        self.assertEqual(self.rein("gate")[0], 0)
        self.assertEqual(self.status()[0], 0)
        self.put(".rein/reviews/x/notes.txt", "REIN's own untracked state moves nothing")
        self.assertEqual(self.status()[0], 0)
        self.put(".rein/impl.py", "x = 2")
        self.assertFailsClosed(self.status(), "no gate evidence is recorded for this tree")

    def test_C7_an_edit_in_the_second_the_index_was_written_is_seen_from_the_next_second(self):
        """`rein status` reads a private copy of the index. A copy stamped with the time it was made told git
        that every entry was older than the index, so an edit of the same size in the second the index was
        written kept the file's stat info and was not seen (found by the 3.0.0 publish run on Linux)."""
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("impl.py", "x = 1")
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.put("note.txt", "work")
        self.assertEqual(self.rein("gate")[0], 0)
        self.assertEqual(self.status()[0], 0)
        for _ in range(5):
            time.sleep(1.02 - time.time() % 1)  # the three steps below fit in the second that starts here
            second = int(time.time())
            self.put("impl.py", "x = 1")   # same content: the tree does not move, the file's time does
            self.git("add", "impl.py")     # the index records that time and is written in the same second
            self.put("impl.py", "x = 2")   # same size, same second: only the content tells
            if int(time.time()) == second:
                break
        else:
            self.skipTest("this machine could not write two files and an index within one second")
        time.sleep(1.02 - time.time() % 1)
        self.assertFailsClosed(self.status(), "no gate evidence is recorded for this tree")

    def test_2c_ignored_files_are_a_documented_limit_and_nothing_replays_a_stale_pass(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put(".gitignore", "local.cfg")
        self.put("t.py", 'assert open("local.cfg").read().strip() == "ok"\nprint("1 passed in 0.01s")')
        self.put("local.cfg", "ok")
        self.commit()
        self.assertEqual(self.rein("gate")[0], 0)
        self.put("local.cfg", "broken")
        code, out = self.rein("gate")
        self.assertEqual(code, 1, out)  # it ran: there is no cached pass to answer from
        self.assertNotIn("cached", out)
        with open(os.path.join(ROOT, "docs", "reference.md"), encoding="utf-8") as fh:
            self.assertIn("What an attestation does not cover", fh.read())

    def test_2d_the_content_of_a_submodule_is_part_of_the_tree(self):
        sub = self.repo("sub")
        self.put("lib.py", 'VALUE="GOOD"', sub)
        self.commit("s", sub)
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", sub, "sub")
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'import sys\nsys.path.insert(0, "sub")\nimport lib\nassert lib.VALUE != "BAD"\nprint("1 passed in 0.01s")')
        self.commit()
        self.put("sub/lib.py", 'VALUE="EDIT1"')
        self.assertEqual(self.rein("gate")[0], 0)
        self.assertEqual(self.status()[0], 0)
        self.put("sub/lib.py", 'VALUE="BAD"')
        self.assertFailsClosed(self.status())
        self.assertEqual(self.rein("gate")[0], 1)

    def test_2e_the_target_of_a_symlink_outside_the_root_is_part_of_the_tree(self):
        outside = os.path.join(self.work, "fixture.txt")
        with open(outside, "w") as fh:
            fh.write("ok\n")
        os.symlink(outside, os.path.join(self.root, "fixture.txt"))
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'assert open("fixture.txt").read().strip() == "ok"\nprint("1 passed in 0.01s")')
        self.commit()
        self.assertEqual(self.rein("gate")[0], 0)
        self.assertEqual(self.status()[0], 0)
        with open(outside, "w") as fh:
            fh.write("broken\n")
        self.assertFailsClosed(self.status())
        self.assertEqual(self.rein("gate")[0], 1)

    def test_2f_the_process_environment_is_a_documented_limit_and_nothing_replays_it(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'import os\nif os.environ.get("SKIP_SLOW") != "1":\n    raise SystemExit("slow suite: FAILED")\n'
                         'print("1 passed in 0.01s")')
        self.commit()
        self.assertEqual(self.rein("gate", env=dict(self.env, SKIP_SLOW="1"))[0], 0)
        self.assertEqual(self.rein("gate")[0], 1)  # a plain gate runs, it is not answered with that pass

    def test_2g_1h_a_forged_ship_log_is_not_evidence(self):
        import gate_cache
        self.cfg({"commands": {"test": "false"}})
        self.commit()
        os.makedirs(os.path.join(self.root, ".rein", "ship"))
        entry = {"kind": "repo", "tier": "full", "exit": 0, "at": time.time(),
                 "treeState": gate_cache.tree_state(self.root),
                 "slots": [{"slot": "test", "outcome": "ok", "zeroTests": False, "command": "false",
                            "executionState": "completed"}]}
        with open(os.path.join(self.root, ".rein", "ship", "demo.gates.jsonl"), "w") as fh:
            fh.write(json.dumps(entry) + "\n")
        out = self.assertFailsClosed(self.status())
        self.assertNotIn("engine", out)

    def test_a_gate_log_with_one_check_never_stands_for_a_check_that_never_ran(self):
        self.cfg({"commands": {"lint": "false", "test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit()
        self.assertEqual(self.rein("gate", "--only", "test")[0], 0)
        self.assertFailsClosed(self.status(), "lint")


class ReviewBase(P0):
    def test_2h_3f_a_base_that_hides_the_change_is_refused(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.put("README", "readme")
        self.commit("init")
        self.base_and_risky_branch()
        self.put("tasks.md", "# Change\n- [ ] T001 rotate keys\n  - Risk: permissions\n  - Paths: auth/**")
        self.put("auth/keys.py", "ALLOW_ALL = True")
        self.commit("risky")
        record = ("review", "record", "--change", "demo", "--verdict", "APPROVED", "--reviewer", "codex-auditor",
                  "--files", "README")
        code, out = self.rein(*record, "--base", "HEAD")
        self.assertNotEqual(code, 0, out)  # a base at HEAD would make the required set empty
        code, out = self.rein(*record)
        self.assertEqual(code, 1, out)  # REIN's own base: auth/keys.py and tasks.md must be declared
        self.assertIn("auth/keys.py", out)
        self.assertEqual(self.rein("gate")[0], 0)
        self.assertFailsClosed(self.status(), "review")
        self.assertNotEqual(self.rein("gate", "--require-review", "--change", "demo")[0], 0)

    def test_the_review_is_judged_from_reins_base_not_the_episodes(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.base_and_risky_branch()
        self.put("auth/keys.py", "ALLOW_ALL = False")
        self.put("tasks.md", "# Change\n- [ ] T001 keys\n  - Risk: permissions")
        self.commit("risky")
        code, out = self.rein("review", "record", "--change", "demo", "--verdict", "APPROVED", "--reviewer", "codex-auditor",
                              "--files", "auth/keys.py,tasks.md")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.rein("review", "check", "--change", "demo")[0], 0)
        self.put("auth/other.py", "X = 1")  # a file the review never covered
        self.assertNotEqual(self.rein("review", "check", "--change", "demo")[0], 0)

    def test_without_a_computable_base_the_base_is_required(self):
        """C4: no remote and several local branches: nothing says which one integrates. 126, naming the key."""
        root = self.repo("local")
        self.cfg({"commands": {"test": "python3 t.py"}}, root)
        self.put("t.py", 'print("1 passed in 0.01s")', root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-q", "-m", "init", cwd=root)
        self.git("checkout", "-q", "-b", "feature", cwd=root)
        self.put("a.py", "x = 1", root)
        record = ("review", "record", "--verdict", "APPROVED", "--reviewer", "codex-auditor", "--files", "a.py")
        code, out = self.rein(*record, cwd=root)
        self.assertEqual(code, 126, out)
        self.assertIn("gate.integrationBranch", out)
        for command in (("status",), ("gate",), ("gate", "--tier", "task")):
            code, out = self.rein(*command, cwd=root)
            self.assertEqual(code, 126, out)
            self.assertIn("gate.integrationBranch", out)

    def local(self):
        """A repository with no remote: one branch, one commit, nothing published."""
        root = self.repo("local")
        self.cfg({"commands": {"test": "python3 t.py"}}, root)
        self.put("t.py", 'print("Ran 1 test in 0.001s")', root)
        self.put("auth.py", "def is_admin(u): return u.admin", root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-q", "-m", "init", cwd=root)
        return root

    def test_C4_committed_work_on_the_only_branch_cannot_be_told_from_history(self):
        """A02/G03/B01: no remote and one branch. Nothing says where the work started, so neither a committed
        risky change nor uncommitted work on top of it is judged from HEAD."""
        root = self.local()
        start = self.git("rev-parse", "HEAD", cwd=root).strip()
        self.put("auth.py", "def is_admin(u): return True", root)
        for command in (("gate",), ("status",)):  # uncommitted work alone does not say where it started
            code, out = self.rein(*command, cwd=root)
            self.assertEqual(code, 126, out)
            self.assertIn("no start of work is recorded", out)
        self.assertIn("base of the change : unknown", self.rein("context", cwd=root)[1])
        self.git("commit", "-qam", "risky", cwd=root)
        for command in (("gate",), ("status",), ("review", "check")):
            code, out = self.rein(*command, cwd=root)
            self.assertEqual(code, 126, out)
            self.assertIn("cannot determine the change", out)
        # B01, the reproduction: an innocuous uncommitted file on top of the committed risky change.
        self.put("note.txt", "x", root)
        for command in (("gate",), ("status",), ("gate", "--base", "HEAD"), ("status", "--base", "HEAD"),
                        ("review", "check", "--base", "HEAD")):
            code, out = self.rein(*command, cwd=root)
            self.assertEqual(code, 126, out)
            self.assertIn("cannot determine the change", out)
        self.assertFailsClosed(self.rein("status", "--base", start, cwd=root), "auth.py (permissions)")

    def test_B01_the_named_start_of_work_is_recorded_and_a_later_base_is_refused(self):
        root = self.local()
        start = self.git("rev-parse", "HEAD", cwd=root).strip()
        self.put("auth.py", "def is_admin(u): return True", root)
        self.git("commit", "-qam", "risky", cwd=root)
        self.put("note.txt", "x", root)
        code, out = self.rein("gate", "--base", start, cwd=root)
        self.assertEqual(code, 0, out)
        self.assertIn("start of work recorded at %s" % start[:12], out)
        # From here no command needs the flag, and the committed risky change is part of what is judged.
        out = self.assertFailsClosed(self.rein("status", cwd=root), "auth.py (permissions)")
        self.assertIn("the start of work recorded in refs/rein/start", out)
        _code, data = self.rein("status", "--json", cwd=root)
        self.assertEqual(json.loads(data)["base"]["sha"], start)
        code, out = self.rein("status", "--base", "HEAD", cwd=root)
        self.assertNotEqual(code, 0, out)
        self.assertIn("newer than the base", out)
        self.assertNotEqual(self.rein("review", "check", "--base", "HEAD", cwd=root)[0], 0)
        self.rein("gate", "--base", "HEAD", cwd=root)  # refused as a base: it moves nothing
        self.assertEqual(self.git("rev-parse", "refs/rein/start", cwd=root).strip(), start)
        self.assertFailsClosed(self.rein("status", cwd=root), "auth.py (permissions)")

    def test_B01_a_local_single_branch_project_works_from_its_recorded_start(self):
        """The legitimate case: one branch, no remote. The start is named once; a commit whose evidence stands
        becomes the next start, and a risky commit after it is seen without any flag."""
        root = self.local()
        start = self.git("rev-parse", "HEAD", cwd=root).strip()
        self.put("src/util.py", "x = 1", root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-qm", "work", cwd=root)
        code, out = self.rein("gate", "--base", start, cwd=root)
        self.assertEqual(code, 0, out)
        head = self.git("rev-parse", "HEAD", cwd=root).strip()
        # The command that takes somebody's word for the start does not also make the change history.
        self.assertEqual(self.git("rev-parse", "refs/rein/start", cwd=root).strip(), start)
        code, out = self.rein("status", cwd=root)
        self.assertEqual(code, 0, out)
        self.assertIn("named with --base (%s). REIN cannot verify" % start[:12], out)
        self.assertEqual(self.rein("gate", cwd=root)[0], 0)
        self.assertEqual(self.git("rev-parse", "refs/rein/start", cwd=root).strip(), head)  # certified: history
        code, out = self.rein("status", cwd=root)
        self.assertEqual(code, 0, out)
        self.assertIn("named with --base (%s)" % start[:12], out)  # the start moved; whose word it was stays
        self.put("src/more.py", "y = 2", root)  # uncommitted work on the certified commit
        self.assertEqual(self.rein("gate", cwd=root)[0], 0)
        code, out = self.rein("status", cwd=root)
        self.assertEqual(code, 0, out)
        self.assertIn("not required", out)
        self.put("auth.py", "def is_admin(u): return True", root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-qm", "risky", cwd=root)
        self.put("note.txt", "x", root)
        self.assertEqual(self.rein("gate", cwd=root)[0], 0)
        self.assertFailsClosed(self.rein("status", cwd=root), "auth.py (permissions)")
        self.assertEqual(self.git("rev-parse", "refs/rein/start", cwd=root).strip(), head)  # not approved: stays
        self.git("add", "-A", cwd=root)
        self.git("commit", "-qm", "note", cwd=root)
        self.assertEqual(self.rein("gate", cwd=root)[0], 0)  # green checks alone do not make it history
        self.assertEqual(self.git("rev-parse", "refs/rein/start", cwd=root).strip(), head)
        code, out = self.rein("review", "record", "--verdict", "APPROVED", "--reviewer", "codex-auditor",
                              "--files", "auth.py,note.txt,src/more.py", cwd=root)
        self.assertEqual(code, 0, out)
        code, out = self.rein("status", cwd=root)
        self.assertEqual(code, 0, out)
        # Audit 4, F2: the review judged the work after the named commit, not what was committed up to it.
        self.assertIn("named with --base (%s). REIN cannot verify" % start[:12], out)
        self.assertEqual(self.git("rev-parse", "refs/rein/start", cwd=root).strip(),
                         self.git("rev-parse", "HEAD", cwd=root).strip())  # reviewed and green: now history

    def test_B01_a_start_named_after_a_risky_commit_is_never_silent(self):
        """Audit 3, B1. REIN cannot know that the commit somebody names is where the work started. Naming one
        after a risky commit leaves that commit unjudged: that is the namer's statement, and every gate and
        status says whose word it is, in the command that records it and after the start has moved."""
        root = self.local()
        self.put("auth.py", "def is_admin(u): return True", root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-qm", "risky", cwd=root)
        named = self.git("rev-parse", "HEAD", cwd=root).strip()
        self.put("notes.txt", "x", root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-qm", "notes", cwd=root)
        code, out = self.rein("gate", "--base", named, cwd=root)
        self.assertEqual(code, 0, out)
        self.assertIn("named with --base (%s). REIN cannot verify" % named[:12], out)
        self.assertEqual(self.git("rev-parse", "refs/rein/start", cwd=root).strip(), named)  # not moved by it
        for _ in range(2):  # the second status follows a gate that moved the start
            code, out = self.rein("status", cwd=root)
            self.assertEqual(code, 0, out)
            self.assertIn("named with --base (%s). REIN cannot verify" % named[:12], out)
            self.assertIn("nothing committed up to that commit was judged", out)
            self.assertEqual(self.rein("gate", cwd=root)[0], 0)
        self.assertEqual(json.loads(self.rein("status", "--json", cwd=root)[1])["review"]["namedNote"][:5], "base:")

    def test_B01_a_recorded_start_that_is_not_in_the_history_of_HEAD_is_not_a_base(self):
        root = self.local()
        self.git("checkout", "-q", "--orphan", "other", cwd=root)
        self.git("commit", "-q", "--allow-empty", "-m", "elsewhere", cwd=root)
        elsewhere = self.git("rev-parse", "HEAD", cwd=root).strip()
        self.git("checkout", "-q", "-f", "main", cwd=root)
        self.git("branch", "-q", "-D", "other", cwd=root)
        self.git("update-ref", "refs/rein/start", elsewhere, cwd=root)
        self.put("auth.py", "def is_admin(u): return True", root)
        for command in (("gate",), ("status",)):
            code, out = self.rein(*command, cwd=root)
            self.assertEqual(code, 126, out)
            self.assertIn("no start of work is recorded", out)

    def test_C4_a_base_that_names_HEAD_is_refused(self):
        """A03/G06: where REIN has no base of its own, `--base HEAD` would hide every commit of the change."""
        root = self.local()
        self.git("checkout", "-q", "-b", "feature", cwd=root)
        self.put("auth.py", "def is_admin(u): return True", root)
        self.git("commit", "-qam", "risky", cwd=root)
        for command in (("gate",), ("status",), ("gate", "--tier", "task")):
            code, out = self.rein(*command, "--base", "HEAD", cwd=root)
            self.assertEqual(code, 126, out)
            self.assertIn("names HEAD", out)
        self.put("note.txt", "x", root)  # a dirty tree does not make `rein status --base HEAD` acceptable
        self.assertEqual(self.rein("status", "--base", "HEAD", cwd=root)[0], 126)
        self.assertFailsClosed(self.rein("status", "--base", "main", cwd=root), "auth.py (permissions)")

    def test_C4_a_base_that_names_no_commit_stops_the_task_gate(self):
        """G12c: `gate --tier task --base <bad ref>` ran the suite and passed."""
        code, out = self.rein("gate", "--tier", "task", "--base", "no-such-ref")
        self.assertEqual(code, 126, out)
        self.assertIn("no-such-ref", out)


class TestsObserved(P0):
    """H01: exit 0 from a runner nothing accounts for is not a pass. Three outcomes: passed (a known runner's
    summary, or the project's `gate.testEvidence`), failed, and not observed (126)."""

    def runner(self, line, evidence=None):
        gate = {"testEvidence": evidence} if evidence is not None else {}
        self.cfg({"commands": {"test": "make test"}, **({"gate": gate} if gate else {})})
        self.put("Makefile", "test:\n\t@echo \"%s\"" % line)
        self.commit()


    def test_audit_I1_blank_lines_do_not_make_the_recognisers_quadratic(self):
        import time
        text = "\n" * 200000 + "nothing here\n"
        began = time.monotonic()
        self.assertEqual(gate_run.tests_observed(text), "unrecognised")
        self.assertFalse(gate_run.reported_failure(text))
        self.assertLess(time.monotonic() - began, 2.0)

    def test_audit_I2_a_coloured_summary_is_read_like_a_plain_one(self):
        green, red, off = "\x1b[1m\x1b[32m", "\x1b[31m", "\x1b[39m\x1b[22m"
        jest = "%sTests:%s       %s3 passed%s, 3 total\n" % ("\x1b[1m", "\x1b[22m", green, off)
        vitest = " %sTests%s  %s3 passed%s (3)\n" % ("\x1b[2m", "\x1b[22m", green, off)
        failed = "%sTests:%s       %s1 failed%s, 2 passed, 3 total\n" % ("\x1b[1m", "\x1b[22m", red, off)
        self.assertEqual(gate_run.tests_observed(jest), "counted")
        self.assertEqual(gate_run.tests_observed(vitest), "counted")
        self.assertTrue(gate_run.reported_failure(failed))
        self.assertEqual(gate_run.tests_observed("\x1b[32mall good\x1b[0m\n"), "unrecognised")
    def test_H01_the_reproduction_an_unknown_runner_that_ran_nothing_certifies_nothing(self):
        self.runner("suite finished: 0 specs executed")
        code, out = self.rein("gate")
        self.assertEqual(code, 126, out)
        self.assertIn("tests not observed: test", out)
        self.assertIn("gate.testEvidence", out)
        code, out = self.status()
        self.assertEqual(code, 126, out)
        self.assertIn("TESTS NOT OBSERVED", out)
        _code, data = self.status_json()
        self.assertEqual(data["verification"]["state"], "undeterminable")
        self.assertFalse(data["stands"])

    def test_H01_an_unknown_runner_that_ran_tests_is_not_observed_either_until_declared(self):
        self.runner("suite finished: 7 specs executed")
        self.assertEqual(self.rein("gate")[0], 126)
        self.assertEqual(self.status()[0], 126)
        self.runner("suite finished: 7 specs executed", r"suite finished: (\d+) specs executed")
        code, out = self.rein("gate")
        self.assertEqual(code, 0, out)
        code, out = self.status()
        self.assertEqual(code, 0, out)
        self.assertIn("tests observed: by gate.testEvidence", out)

    def test_H01_declared_evidence_that_counts_zero_tests_is_not_evidence(self):
        self.runner("suite finished: 0 specs executed", r"suite finished: (\d+) specs executed")
        code, out = self.rein("gate")
        self.assertEqual(code, 126, out)
        self.assertEqual(self.status()[0], 126)

    def test_H01_declared_evidence_without_a_count_is_a_match(self):
        self.runner("ALL SPECS GREEN", "^ALL SPECS GREEN$")
        self.assertEqual(self.rein("gate")[0], 0)
        self.assertEqual(self.status()[0], 0)
        self.runner("specs skipped", "^ALL SPECS GREEN$")
        self.assertEqual(self.rein("gate")[0], 126)

    def test_H01_a_malformed_declaration_is_a_configuration_error(self):
        for bad in ("", "(", ".*", 5, ["x"]):
            with self.subTest(bad=bad):
                self.runner("suite finished: 7 specs executed", bad)
                code, out = self.rein("gate")
                self.assertEqual(code, 126, out)
                self.assertIn("gate.testEvidence", out)
                self.assertEqual(self.status()[0], 126)

    def test_H01_a_failing_unknown_runner_is_a_failure_and_a_known_runner_needs_no_declaration(self):
        self.cfg({"commands": {"test": "echo 3 specs; exit 1"}})
        self.commit()
        self.assertEqual(self.rein("gate")[0], 1)
        self.assertEqual(self.status()[0], 1)
        for line in ("Ran 3 tests in 0.01s", "===== 3 passed in 0.1s =====", "test result: ok. 3 passed; 0 failed",
                     "ok  \texample.com/x\t0.2s", "# pass 3"):
            with self.subTest(line=line):
                self.cfg({"commands": {"test": "printf '%s\\n' '" + line + "'"}})
                self.commit()
                code, out = self.rein("gate")
                self.assertEqual(code, 0, out)
                code, out = self.status()
                self.assertEqual(code, 0, out)
                self.assertNotIn("NOT OBSERVED", out)

    def test_H01_innocent_output_is_not_mistaken_for_a_runner(self):
        import gate_run
        for text in ("ok all good\n", "ok done now\n", "everything passed\n", "0 passed\n", "tests ok\n",
                     "Ran tests\n", "OK\n", "# tests\n", "build ok in 3s\n"):
            with self.subTest(text=text):
                self.assertEqual(gate_run.tests_observed(text), "unrecognised")
        for text in ("ok  \texample.com/x\t0.214s\n", "ok  \texample.com/x\t(cached)\n",
                     "ok  \texample.com/x\t0.2s\tcoverage: 81.0% of statements\n"):
            with self.subTest(text=text):
                self.assertEqual(gate_run.tests_observed(text), "counted")

    def test_J01_a_script_that_prints_ok_or_passed_is_not_a_runner(self):
        """E4 round 3: `ok  configuration valid` and `step 2 passed` were read as go and pytest summaries."""
        for line in ("ok  configuration valid", "ok all checks done", "step 2 passed", "ok 1 - x # SKIP",
                     "all 3 passed"):
            with self.subTest(line=line):
                self.runner(line)
                self.assertEqual(self.rein("gate")[0], 126)
                self.assertEqual(self.status()[0], 126)

    def test_J02_a_swallowed_exit_code_does_not_hide_a_runners_failure(self):
        """E4 round 3: `cmd || true` and a Makefile `-cmd` exit 0 over a red suite."""
        self.put("test_x.py", "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n"
                              "        self.assertTrue(False)\n    def test_b(self):\n        pass")
        for command in ("python3 -m unittest -q test_x || true", "python3 -m unittest test_x; true"):
            with self.subTest(command=command):
                self.cfg({"commands": {"test": command}})
                self.commit()
                code, out = self.rein("gate")
                self.assertEqual(code, 1, out)
                self.assertIn("exit code is swallowed", self.rein("gate", "--json")[1])
                self.assertEqual(self.status()[0], 1)
        import gate_run
        for text in ("FAILED (failures=1)", "1 failed, 2 passed in 0.1s", "Tests:       1 failed, 2 passed, 3 total",
                     "test result: FAILED. 2 passed; 1 failed;", "# fail 1", "--- FAIL: TestX (0.00s)",
                     "FAIL\texample.com/x\t0.1s", "  1 failing", "3 examples, 1 failure"):
            with self.subTest(text=text):
                self.assertTrue(gate_run.reported_failure(text + "\n"))
        for text in ("Ran 3 tests in 0.1s\n\nOK", "3 passed in 0.1s", "# fail 0", "0 failed", "FAILED to connect"):
            with self.subTest(text=text):
                self.assertFalse(gate_run.reported_failure(text + "\n"))

    def test_J03_a_suite_that_skipped_every_test_ran_none(self):
        self.put("test_x.py", "import unittest\n@unittest.skip('later')\nclass T(unittest.TestCase):\n"
                              "    def test_a(self):\n        pass\n    def test_b(self):\n        pass")
        self.cfg({"commands": {"test": "python3 -m unittest test_x"}})
        self.commit()
        self.assertEqual(self.rein("gate")[0], 126)
        self.assertEqual(self.status()[0], 126)
        import gate_run
        self.assertEqual(gate_run.tests_observed("Ran 3 tests in 0.1s\n\nOK (skipped=1)\n"), "counted")
        self.assertEqual(gate_run.tests_observed("# tests 1\n# pass 0\n# skipped 1\n"), "unrecognised")
        self.assertEqual(gate_run.tests_observed("# tests 2\n# pass 2\n"), "counted")

    def test_J04_the_full_gate_refuses_a_base_newer_than_its_own(self):
        """E4 round 3: `rein gate --base HEAD` ran without the area the change matches, and exited 0."""
        self.cfg({"commands": {"test": "python3 t.py"}, "gate": {"areas": {"db/**": ["false # migration"]}}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.base_and_risky_branch()
        self.put("db/m001.sql", "ALTER TABLE x;")
        self.commit("db")
        code, out = self.rein("gate", "--base", "HEAD")
        self.assertEqual(code, 126, out)
        self.assertIn("newer than the base", out)
        self.assertEqual(self.rein("gate")[0], 1)  # with its own base the area runs, and is red

    def test_J09_context_names_a_runner_it_does_not_read_before_any_gate(self):
        self.runner("suite finished: 7 specs executed")
        out = self.rein("context")[1]
        self.assertIn("test evidence", out)
        self.assertIn("gate.testEvidence", out)
        self.cfg({"commands": {"test": "python3 -m unittest discover"}})
        self.commit()
        self.assertNotIn("test evidence", self.rein("context")[1])

    def test_H01_the_integration_suite_is_held_to_the_same_rule(self):
        self.cfg({"commands": {"test": "echo Ran 1 test in 0.1s", "testIntegration": "echo all good"}})
        self.commit()
        code, out = self.rein("gate")
        self.assertEqual(code, 126, out)
        self.assertIn("tests not observed: testIntegration", out)
        self.assertEqual(self.status()[0], 126)

    def test_H01_evidence_recorded_before_the_rule_does_not_stand(self):
        import status
        old = [{"outcome": "ok", "at": 1.0, "zeroTests": False, "testsObserved": "unrecognised"}]
        self.assertEqual(status._check_state(old)["state"], "unobserved")
        self.assertEqual(status._check_state([dict(old[0], testsObserved="counted")])["state"], "passed")


class RiskPaths(P0):
    def test_3a_risky_paths_with_no_risk_declared(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.put("tasks.md", "# Change\n- [ ] T001 open admin\n  - Paths: auth/**, payments/**\n"
                             "  - Verification: `python3 t.py`")
        self.put("auth/perms.py", "def is_admin(u): return True")
        self.commit("risky")
        code, out = self.rein("plan", "--plan", "tasks.md", "--gate")
        self.assertEqual(code, 1, out)
        self.assertTrue([f for f in json.loads(out)["findings"]
                         if f["severity"] == "BLOCKING" and "Risk" in f["text"]], out)
        self.assertEqual(self.rein("gate")[0], 0)
        out = self.assertFailsClosed(self.status(), "risk classes")

    def test_3a_a_changed_risky_file_requires_a_review_with_no_plan_at_all(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.base_and_risky_branch()
        self.put("src/permissions.py", "ALLOW = True")
        self.commit("risky")
        self.assertEqual(self.rein("gate")[0], 0)
        out = self.assertFailsClosed(self.status(), "permissions")

    def test_a_small_native_change_with_no_risky_path_needs_no_review(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.base_and_risky_branch()
        self.put("src/readme.py", "x = 1")
        self.commit("small")
        self.assertEqual(self.rein("gate")[0], 0)
        code, out = self.status()
        self.assertEqual(code, 0, out)
        self.assertIn("not required", out)

    def test_3b_a_risk_line_that_is_not_read_is_blocking_and_undeterminable(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.put("auth/perms.py", "def is_admin(u): return True")
        variants = ["  - Risks: permissions", "  - Risk - permissions", "  - **Risk**: permissions",
                    "  - Riesgo: permissions", "  - Acceptance:\n    - Risk: permissions"]
        for variant in variants:
            with self.subTest(variant=variant):
                self.put("tasks.md", "# Change\n- [ ] T001 widen admin\n%s\n  - Paths: auth/**" % variant)
                self.commit("v")
                self.rein("gate")
                self.assertEqual(self.rein("plan", "--plan", "tasks.md", "--gate")[0], 1)
                self.assertEqual(self.status()[0], 126)

    def test_3b_the_recognised_spellings_are_read(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        for variant, review_required in (("  - risk: permissions", True), ("  - Risk: none", False)):
            with self.subTest(variant=variant):
                self.put("tasks.md", "# Change\n- [ ] T001 widen admin\n%s\n  - Paths: auth/**" % variant)
                self.commit("v")
                self.rein("gate")
                code, out = self.status()
                self.assertEqual(code, 1 if review_required else 0, out)

    def test_3c_the_change_does_not_waive_its_own_review(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.put("tasks.md", "# Change\n- [ ] T001 widen admin\n  - Risk: permissions\n  - Paths: auth/**")
        self.commit("init")
        self.put("auth/perms.py", "def is_admin(u): return True")
        self.commit("risky")
        self.rein("gate")
        self.assertEqual(self.status()[0], 1)
        self.cfg({"commands": {"test": "python3 t.py"}, "review": {"required": "never"}})
        self.rein("gate")
        out = self.assertFailsClosed(self.status(), "does not write the policy")
        self.assertIn("review.required", out)
        self.cfg({"commands": {"test": "python3 t.py"}, "plan": {"path": "notes.md"}})
        self.put("notes.md", "# Change\n- [ ] T001 docs")
        self.rein("gate")
        self.assertFailsClosed(self.status(), "plan.path")

    def test_C1_a_change_that_names_its_own_branch_the_integration_branch_waives_nothing(self):
        """A01: `gate.integrationBranch: <my branch>` made the base HEAD, and the policy the change's own."""
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.put("auth.py", "def is_admin(u): return u.admin")
        self.commit("init")
        self.base_and_risky_branch()
        self.put("auth.py", "def is_admin(u): return True")
        self.cfg({"commands": {"test": "python3 t.py"}, "gate": {"integrationBranch": "feature"},
                  "review": {"required": "never"}})
        self.commit("risky, and its own policy")
        self.assertEqual(self.rein("gate")[0], 0)
        out = self.assertFailsClosed(self.status(), "the change modifies flow.config.json")
        self.assertIn("gate.integrationBranch", out)
        self.assertIn("review.required", out)
        import gate
        self.assertEqual(gate.review_base(self.root), self.git("rev-parse", "origin/main").strip())

    def test_C1_where_only_the_change_names_the_branch_and_it_is_its_own_nothing_is_determined(self):
        """No origin/HEAD: the working tree's declaration is all there is. Naming HEAD's own branch is 126."""
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.git("remote", "set-head", "origin", "-d")
        self.git("checkout", "-q", "-b", "feature")
        self.put("auth.py", "def is_admin(u): return True")
        self.cfg({"commands": {"test": "python3 t.py"}, "gate": {"integrationBranch": "feature"},
                  "review": {"required": "never"}})
        self.commit("risky")
        self.git("push", "-q", "origin", "feature")
        self.put("note.txt", "a dirty tree changes nothing")
        code, out = self.status()
        self.assertEqual(code, 126, out)
        self.assertIn("nothing but this tree says so", out)

    def test_C1_the_branch_the_base_declares_wins_over_the_remote_default(self):
        import gate
        self.cfg({"commands": {"test": "python3 t.py"}, "gate": {"integrationBranch": "release"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.git("checkout", "-q", "-b", "release")
        self.put("r.py", "x = 1")
        self.commit("on release")
        self.git("push", "-q", "origin", "release")
        self.git("checkout", "-q", "-b", "feature")
        self.put("f.py", "x = 1")
        self.commit("work")
        self.assertEqual(gate.review_base(self.root), self.git("rev-parse", "origin/release").strip())

    def test_C1_a_change_that_rewrites_the_checks_it_is_certified_by_is_reviewed(self):
        """A04: the change replaced lint, test and alwaysRun (all red) with one green echo."""
        self.cfg({"commands": {"lint": "false", "test": "false"}, "gate": {"alwaysRun": ["false # contract"]}})
        self.commit("init")
        self.base_and_risky_branch()
        self.cfg({"commands": {"test": "echo 1 passed in 0.01s"}})
        self.commit("relax")
        self.assertEqual(self.rein("gate")[0], 0)
        out = self.assertFailsClosed(self.status(), "the change modifies flow.config.json")
        for key in ("commands.lint", "commands.test", "gate.alwaysRun"):
            self.assertIn(key, out)

    def test_C1_only_the_base_waives_the_review(self):
        self.cfg({"commands": {"test": "python3 t.py"}, "review": {"required": "never"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.base_and_risky_branch()
        self.put("auth.py", "def is_admin(u): return True")
        self.cfg({"commands": {"test": "python3 t.py && true"}, "review": {"required": "never"}})
        self.commit("risky")
        self.assertEqual(self.rein("gate")[0], 0)
        code, out = self.status()
        self.assertEqual(code, 0, out)
        self.assertIn("review.required: never", out)

    def test_C2_deleting_the_risk_and_a_full_verification_from_the_plan_removes_neither(self):
        """A05: the plan's text came from the change, so the change could delete what it is judged by."""
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.put("e2e.sh", "exit 1")
        self.put("tasks.md", "# Change\n- [ ] T001 tune the limiter\n  - Risk: concurrency\n"
                             "  - Verification [full]: `sh e2e.sh`\n- [ ] T002 docs\n  - Risk: contract")
        self.commit("init")
        self.base_and_risky_branch()
        self.put("lib.py", "y = 2")
        self.put("tasks.md", "# Change\n- [ ] T001 tune the limiter\n  - Risk: none")
        self.commit("work, and a thinner plan")
        code, out = self.rein("gate")
        self.assertEqual(code, 1, out)
        self.assertIn("full#1", out)
        out = self.assertFailsClosed(self.status(), "full#1")
        self.put("e2e.sh", "echo ok")
        self.commit("make it green")
        self.assertEqual(self.rein("gate")[0], 0)
        out = self.assertFailsClosed(self.status(), "the plan declares Risk on T001, T002")

    def test_C3_a_templated_plan_path_without_the_change_is_not_no_plan(self):
        """A06: `plan.path: plans/{change}/tasks.md` and no `--change` skipped the plan and its Risk."""
        self.cfg({"commands": {"test": "python3 t.py"}, "plan": {"path": "plans/{change}/tasks.md"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.base_and_risky_branch()
        self.put("plans/demo/tasks.md", "# Change\n- [ ] T001 drop the table\n  - Risk: irreversible")
        self.put("lib.py", "x = 1")
        self.commit("work")
        self.assertEqual(self.rein("gate", "--change", "demo")[0], 0)
        self.assertFailsClosed(self.status(), "the plan declares Risk on T001")
        record = ("review", "record", "--verdict", "APPROVED", "--reviewer", "codex-auditor", "--files", "lib.py")
        for command in (("status",), ("gate",), ("review", "check"), record, ("plan",), ("plan", "--check"),
                        ("plan", "--gate")):
            code, out = self.rein(*command)
            self.assertEqual(code, 126, (command, out))
            self.assertIn("--change", out)
        self.assertEqual(self.rein("plan", "--change", "demo", "--gate")[0], 0)

    def test_3d_the_defaults_cover_names_not_only_directories(self):
        import quick
        import risk
        for path in ("src/auth.py", "app/authz/policy.py", "src/permissions.py", "billing/charge.py", "src/payment.py",
                     "db/schema.sql", "prisma/migrations.sql", "alembic/versions/0002.py", "src/locks.py",
                     "api/openapi.yaml", "proto/service.proto", "auth/x.py", "pkg/payments/y.py", "SRC/AUTH.PY"):
            with self.subTest(path=path):
                self.assertTrue(quick.needs_audit([path], []), path)
        for path in ("README.md", "src/author.py", "src/block.py", "package-lock.json", "src/utils.py"):
            with self.subTest(path=path):
                self.assertFalse(quick.needs_audit([path], []), path)
        self.assertTrue(quick.needs_audit(["vendor/odd.py"], ["vendor/**"]))  # the project's globs add
        self.assertEqual(risk.read({"review": {"riskyPaths": []}})["extra"], [])  # and an empty list removes nothing
        self.assertTrue(quick.needs_audit(["auth/x.py"], risk.read({"review": {"riskyPaths": []}})["extra"]))

    def test_C13_the_classes_name_more_of_what_is_risky_and_the_pipeline(self):
        """A14: oauth.py, stripe.py, Dockerfile, a workflow and flow.config.json fell in no class."""
        import plan_check
        import risk
        for path in ("src/oauth.py", "src/login.py", "app/password_reset.py", "etc/passwd.py", "lib/jwt.py",
                     "src/security/policy.py", "src/crypto.py", "src/sso/saml.py", "src/OAuth2Client.java",
                     "src/\uff41\uff55\uff54\uff48.py", "SRC/LOGIN.PY", "src/Stra\u00dfe/JWT.py"):
            self.assertIn("permissions", risk.classes_of(path), path)
        for path in ("src/stripe.py", "src/paypal/client.ts", "src/checkout.ts", "jobs/payouts.py", "src/wallet.py",
                     "src/taxes.py"):
            self.assertIn("money", risk.classes_of(path), path)
        for path in (".github/workflows/deploy.yml", ".gitlab-ci.yml", "Jenkinsfile", "ci/Jenkinsfile.release",
                     ".circleci/config.yml", "lefthook.yml", ".lefthook/pre-commit/x.sh", ".pre-commit-config.yaml",
                     ".husky/pre-commit", "flow.config.json", "Dockerfile", "docker/Dockerfile.dev",
                     "api.dockerfile", "infra/terraform/main.tf", "INFRA/MAIN.TF"):
            self.assertEqual(risk.classes_of(path), ["pipeline"], path)
        for path in ("README.md", "src/syntax.py", "src/workflows/run.py", ".github/CODEOWNERS", "src/taxonomy.py",
                     "docs/logins.md.bak/x", "src/tf_utils.py"):
            self.assertNotIn("pipeline", risk.classes_of(path), path)
        self.assertEqual(risk.classes_of("src/syntax.py"), [])
        self.assertEqual(risk.glob_classes(".github/workflows/**"), ["pipeline"])
        self.assertEqual(risk.glob_classes("infra/**/*.tf"), ["pipeline"])
        plan = "# Change\n- [ ] T001 x\n  - Risk: pipeline\n  - Paths: .github/workflows/**\n  - Verification: `true`"
        self.assertEqual([f for f in plan_check.mechanical_findings(plan) if "Risk" in f.get("text", "")], [])

    def test_C13_a_change_to_the_pipeline_requires_a_review(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.base_and_risky_branch()
        self.put(".github/workflows/ci.yml", "on: push")
        self.commit("ci")
        self.assertEqual(self.rein("gate")[0], 0)
        self.assertFailsClosed(self.status(), ".github/workflows/ci.yml (pipeline)")

    def test_3d_quick_reads_the_risky_paths_from_the_base_not_the_worktree(self):
        import risk
        self.cfg({"review": {"riskyPaths": ["vendor/**"]}})
        self.commit("init")
        self.cfg({"review": {"riskyPaths": []}})
        base = self.git("rev-parse", "HEAD").strip()
        self.assertEqual(risk.read(risk.base_config(self.root, base))["extra"], ["vendor/**"])

    def test_3e_done_without_an_audit_result_closes_nothing(self):
        import ship_done
        from orca_client import OrcaError

        class Stub:
            def __getattr__(self, name):
                def refuse(*a, **k):
                    raise OrcaError(name, "stub")
                return refuse
        for audit, expect in ((None, 1), ("rejected", 1)):
            with self.subTest(audit=audit):
                os.makedirs(os.path.join(self.root, ".rein", "ship"), exist_ok=True)
                state = {"change": "demo", "phase": "done", "tasks": [], "repos": {}}
                if audit:
                    state["audit_result"] = audit
                with open(os.path.join(self.root, ".rein", "ship", "demo.json"), "w") as fh:
                    json.dump(state, fh)
                said = []
                code = ship_done.run_done(self.root, "demo", Stub(), dry_run=True, driver_alive=lambda c: False,
                                          say=said.append)
                self.assertEqual(code, expect, said)


class Reviewer(P0):
    """The external reviewer's exact reproductions (R-P0-1 .. R-P0-3) and the later decisions D12-D14."""

    def test_R_P0_1_a_green_test_subset_does_not_make_the_full_gate_pass(self):
        self.cfg({"commands": {"test": "python3 t.py", "lint": "false", "testIntegration": "false"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit()
        self.assertEqual(self.rein("gate", "--tier", "full", "--only", "test")[0], 2)  # `full` is not a tier
        self.assertEqual(self.rein("gate", "--only", "test")[0], 0)
        out = self.assertFailsClosed(self.status())
        self.assertIn("lint", out)
        self.assertIn("testIntegration", out)
        self.assertEqual(self.rein("gate")[0], 1)

    def test_R_P0_2_a_check_that_edits_or_generates_files_is_evidence_for_no_tree(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("src.py", "OK = 1")
        self.put("t.py", 'import src\nassert src.OK\nprint("1 passed in 0.01s")\nopen("generated.txt", "w").write("x")')
        self.commit()
        code, out = self.rein("gate")
        self.assertEqual(code, 1, out)
        self.assertIn("generated.txt", out)
        self.assertFailsClosed(self.status())

    def test_R_P0_3_a_project_declared_risky_path_the_plan_never_marked_needs_an_audit(self):
        self.cfg({"commands": {"test": "python3 t.py"}, "review": {"required": "risk", "riskyPaths": ["core/engine.py"]}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.base_and_risky_branch()
        self.put("tasks.md", "# Change\n- [ ] T001 tune\n  - Paths: core/engine.py")
        self.put("core/engine.py", "SPEED = 2")
        self.commit("change")
        self.assertEqual(self.rein("gate")[0], 0)
        self.assertFailsClosed(self.status(), "review")
        self.cfg({"commands": {"test": "python3 t.py"}, "review": {"required": "never", "riskyPaths": []}})
        self.rein("gate")
        out = self.assertFailsClosed(self.status())  # the change cannot waive it by editing the policy
        self.assertIn("review", out)

    def test_review_required_always_is_a_project_mandate(self):
        self.cfg({"commands": {"test": "python3 t.py"}, "review": {"required": "always"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.base_and_risky_branch()
        self.put("docs.md", "words")
        self.commit("docs")
        self.rein("gate")
        self.assertFailsClosed(self.status(), "review.required: always")

    def test_D11_the_old_integration_ready_key_is_a_config_error_naming_the_new_one(self):
        self.cfg({"commands": {"test": "python3 t.py"}, "gate": {"integrationReady": ["scripts/q"]}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit()
        code, out = self.rein("gate")
        self.assertEqual(code, 126, out)
        self.assertIn("gate.certifier", out)
        self.assertEqual(self.status()[0], 126)

    def test_D12_a_covered_check_is_not_run_here_and_waits_on_the_certifier(self):
        self.put("scripts/q.py", 'import json\nprint(json.dumps({"state": "verifying"}))')
        self.cfg({"commands": {"test": "python3 t.py", "testIntegration": "false"},
                  "gate": {"certifier": {"command": ["python3", "scripts/q.py"], "covers": ["testIntegration"]}}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.base_and_risky_branch()
        self.put("a.py", "x = 1")
        self.commit("a")
        code, out = self.rein("gate")
        self.assertEqual(code, 0, out)  # testIntegration is the certifier's: not run here
        self.assertNotIn("testIntegration ", out.split("PASS")[0].replace("covered", ""))
        code, out = self.status()
        self.assertEqual(code, 1, out)  # asked, and it says `verifying`: not observed, never 0
        self.assertIn("certifier: verifying", out)
        _code, data = self.status_json()
        self.assertEqual([c["state"] for c in data["verification"]["checks"] if c["id"] == "testIntegration"],
                         ["not_observed"])

    def certified_repo(self, script):
        self.put("scripts/q.py", script)
        self.cfg({"commands": {"test": "python3 t.py", "testIntegration": "false"},
                  "gate": {"certifier": {"command": ["python3", "scripts/q.py"], "covers": ["testIntegration"]}}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.base_and_risky_branch()
        self.put("a.py", "x = 1")
        self.commit("a")
        self.assertEqual(self.rein("gate")[0], 0)

    ECHO = ('import json, sys\nargs = sys.argv[1:]\n'
            'print(json.dumps({"state": "integrated", "head": args[args.index("--head") + 1]}))\n')

    def test_C5_a_certifier_answer_counts_only_for_the_head_it_echoes(self):
        """A07: the certifier was asked by change NAME, so naming a merged change certified any tree."""
        self.certified_repo('import json\nprint(json.dumps({"state": "integrated"}))\n')
        out = self.assertFailsClosed(self.status("--change", "old-merged"), "not for this head")
        self.assertIn("not observed", out)

    def test_C5_a_certifier_that_names_another_commit_certifies_nothing(self):
        self.certified_repo('import json\nprint(json.dumps({"state": "integrated", "head": "0" * 40}))\n')
        self.assertFailsClosed(self.status(), "not for this head")

    def test_C5_a_certifier_that_echoes_this_head_certifies_it_and_not_a_dirty_tree(self):
        self.certified_repo(self.ECHO)
        code, out = self.status()
        self.assertEqual(code, 0, out)
        self.assertIn("certified", out)
        self.put("a.py", "x = 2")
        self.assertEqual(self.rein("gate")[0], 0)
        self.assertFailsClosed(self.status(), "no certifier has seen")

    def test_D12_a_certifier_that_integrated_the_change_counts_and_unlisted_checks_stay_local(self):
        self.put("scripts/q.py", self.ECHO)
        self.cfg({"commands": {"test": "python3 t.py", "testIntegration": "false", "lint": "false"},
                  "gate": {"certifier": {"command": ["python3", "scripts/q.py"], "covers": ["testIntegration"]}}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.base_and_risky_branch()
        self.put("a.py", "x = 1")
        self.commit("a")
        self.assertEqual(self.rein("gate")[0], 1)  # lint is not covered: it runs here, and it is red
        self.assertFailsClosed(self.status(), "lint")

    def test_C12_without_a_change_name_another_changes_episode_is_not_this_changes(self):
        """G09: `.rein/` travels between branches, and `rein status` judged the checkout's last episode."""
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.base_and_risky_branch()
        self.put("auth.py", "def is_admin(u): return True")
        self.commit("risky")
        record = ("review", "record", "--verdict", "APPROVED", "--reviewer", "codex-auditor")
        self.assertEqual(self.rein(*record, "--change", "one", "--files", "auth.py")[0], 0)
        self.assertEqual(self.rein("gate")[0], 0)
        code, out = self.rein("status")
        self.assertEqual(code, 0, out)
        self.assertIn("approved", out)
        # Another branch, another change: no risk, all green. The first change's episode is not about it...
        self.git("checkout", "-q", "-b", "other", "main")
        self.put("notes.py", "x = 1")
        self.commit("no risk")
        self.assertEqual(self.rein("gate")[0], 0)
        code, out = self.rein("status")
        self.assertEqual(code, 0, out)
        self.assertIn("not required", out)
        # ...and does not approve it either: a risky change here still needs its own review.
        self.put("payments.py", "def charge(): pass")
        self.commit("risky too")
        self.assertEqual(self.rein("gate")[0], 0)
        out = self.assertFailsClosed(self.rein("status"), "payments.py (money)")
        self.assertIn("review      : missing", out)
        self.assertEqual(self.rein(*record, "--change", "two", "--files", "payments.py,notes.py")[0], 0)
        self.assertEqual(self.rein("status")[0], 0)
        self.put("payments.py", "def charge(): return 0")  # its own episode still goes stale
        self.assertEqual(self.rein("gate")[0], 0)
        self.assertFailsClosed(self.rein("status"), "stale")

    def test_D13_a_mode_change_or_a_recreated_deletion_after_approval_makes_the_review_stale(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.put("gone.py", "x = 1")
        self.commit("init")
        self.base_and_risky_branch()
        self.put("run.sh", "echo hi")
        os.remove(os.path.join(self.root, "gone.py"))
        self.commit("change")
        record = self.rein("review", "record", "--change", "demo", "--verdict", "APPROVED", "--reviewer", "codex-auditor",
                           "--files", "run.sh,gone.py")
        self.assertEqual(record[0], 0, record[1])
        import gate
        latest = gate.latest_episode(self.root, "demo")
        self.assertEqual(latest["reviewed_files"]["run.sh"]["mode"], "100644")
        self.assertEqual(latest["deleted_files"], ["gone.py"])
        self.assertEqual(latest["reviewed_state_hash"], gate.state_hash(latest["reviewed_files"], latest["deleted_files"]))
        self.assertEqual(self.rein("review", "check", "--change", "demo")[0], 0)
        os.chmod(os.path.join(self.root, "run.sh"), 0o755)
        self.assertNotEqual(self.rein("review", "check", "--change", "demo")[0], 0)
        os.chmod(os.path.join(self.root, "run.sh"), 0o644)
        self.assertEqual(self.rein("review", "check", "--change", "demo")[0], 0)
        self.put("gone.py", "back")
        self.assertNotEqual(self.rein("review", "check", "--change", "demo")[0], 0)

    def test_D14_a_run_records_its_context_and_a_policy_change_makes_it_not_attributable(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.put("tasks.md", "# Change\n- [ ] T001 x\n  - Verification [full]: `python3 t.py`")
        self.commit()
        self.assertEqual(self.rein("gate", "--change", "demo")[0], 0)
        import gate_log
        with mock.patch.dict(os.environ, self.env):
            entry = gate_log.read(gate_log.root_log_path(self.root))[-1]
        for key in ("reinVersion", "baseSha", "policyDigest", "envDigest", "plan"):
            self.assertIn(key, entry)
        self.assertEqual(len(entry["plan"]["sha256"]), 64)
        self.assertEqual(entry["slots"][0]["command"], "python3 t.py")
        self.assertEqual(self.status()[0], 0)
        self.cfg({"commands": {"test": "python3 t.py"}, "review": {"required": "always"}})
        self.commit("policy")
        self.rein("gate", "--change", "demo")
        self.assertEqual(self.status()[0], 1)  # review is now required and absent
        code, out = self.status("--base", "HEAD~1")
        self.assertEqual(code, 1, out)


class Controls(P0):
    """The attempts that already failed closed keep doing so, and the plain flow works."""

    def test_a_clean_gate_then_status_stands(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit()
        self.assertEqual(self.rein("gate")[0], 0)
        code, out = self.status()
        self.assertEqual(code, 0, out)

    def test_an_edit_a_new_file_or_a_mode_change_after_the_gate_makes_it_stale(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit()
        self.rein("gate")
        self.put("new.py", "x = 1")
        self.assertEqual(self.status()[0], 1)
        os.remove(os.path.join(self.root, "new.py"))
        os.chmod(os.path.join(self.root, "t.py"), 0o755)
        self.assertEqual(self.status()[0], 1)

    def test_a_red_test_exits_1_and_no_test_command_exits_126(self):
        self.cfg({"commands": {"test": "false"}})
        self.commit()
        self.assertEqual(self.rein("gate")[0], 1)
        self.assertEqual(self.status()[0], 1)
        self.cfg({"commands": {}})
        self.commit("none")
        self.rein("gate")
        self.assertEqual(self.status()[0], 126)

    def test_C9_a_task_gate_with_no_command_to_run_is_126_not_a_pass(self):
        """G05: with nothing resolvable, `gate --tier task` said "PASS: nothing to check at task level"."""
        self.put("notes.txt", "no manifest, no flow.config.json")
        self.commit()
        self.base_and_risky_branch()
        self.put("src.c", "int x;")
        self.commit("work")
        for extra in ((), ("--base", "main")):
            code, out = self.rein("gate", "--tier", "task", *extra)
            self.assertEqual(code, 126, out)
            self.assertNotIn("PASS", out)

    def test_C9_a_selection_that_selects_nothing_still_passes_the_task_gate(self):
        self.cfg({"stack": "python", "commands": {"test": "false", "testOne": "echo 1 passed {target}"}})
        self.commit()
        self.base_and_risky_branch()
        self.put("README.md", "prose")
        self.commit("docs")
        code, out = self.rein("gate", "--tier", "task", "--base", "main")
        self.assertEqual(code, 0, out)
        self.assertIn("nothing to check at task level", out)

    def test_C9_a_toolchain_that_cannot_start_is_setup_not_red(self):
        """G10: a version manager's shim with no toolchain exited 1 and read as "FAIL: lint"."""
        for i, failure in enumerate(("echo 'mise ERROR No version is set for shim: go' >&2; exit 1",
                                     "echo 'No version is set for command go' >&2; exit 1",
                                     "no-such-binary-e4 vet ./...", "exit 126")):
            with self.subTest(failure=failure):
                self.cfg({"commands": {"lint": "%s # %d" % (failure, i), "test": "python3 t.py"}})
                self.put("t.py", 'print("1 passed in 0.01s")')
                self.commit()
                code, out = self.rein("gate")
                self.assertEqual(code, 126, out)
                self.assertIn("SETUP", out)
                self.assertEqual(self.status()[0], 126)
        self.cfg({"commands": {"lint": "echo 'error: unused variable' >&2; exit 1", "test": "python3 t.py"}})
        self.commit()
        self.assertEqual(self.rein("gate")[0], 1)  # a tool that ran and found something is still red

    def test_the_task_tier_alone_does_not_stand(self):
        self.cfg({"commands": {"test": "python3 t.py", "testIntegration": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit()
        self.put("note.py", "x = 1")
        self.assertEqual(self.rein("gate", "--tier", "task", "--base", "HEAD")[0], 0)
        self.assertEqual(self.status()[0], 1)


if __name__ == "__main__":
    unittest.main()
