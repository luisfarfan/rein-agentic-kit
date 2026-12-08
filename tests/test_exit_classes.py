"""One exit class and a clear message for the cases E4 round 3 found uneven (J10-J13).

J10 a base REIN cannot compute is 126 for the full gate and for status. J11 a gate whose every check belongs to
the certifier is green. J12 the implementer cannot review under any spelling of the word. J13 the message says
what is wrong (an abbreviated certifier head, a declared `gate.testEvidence` that did not match).
"""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import json
import os
import sys
import unittest

from test_p0 import P0, ROOT

sys.path.insert(0, os.path.join(ROOT, "plugins", "rein", "lib"))


class BaseExitClass(P0):
    """J10: a base REIN cannot compute is 126 for the full gate and for status, whoever says why."""

    def local(self, config):
        """No remote, three local branches; the work is on `feat/y`."""
        root = self.repo("local")
        self.put("t.py", 'print("1 passed in 0.01s")', root)
        self.cfg({"commands": {"test": "python3 t.py"}, **config}, root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-q", "-m", "init", cwd=root)
        self.git("branch", "dev", cwd=root)
        self.git("checkout", "-q", "-b", "feat/y", cwd=root)
        self.put("a.py", "x = 1", root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-q", "-m", "work", cwd=root)
        return root

    def test_J10_status_with_a_base_that_names_no_commit_is_126(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit()
        for args in (("status", "--base", "nosuchref"), ("gate", "--base", "nosuchref"),
                     ("gate", "--tier", "task", "--base", "nosuchref")):
            code, out = self.rein(*args)
            self.assertEqual(code, 126, (args, out))
            self.assertIn("nosuchref", out)

    def test_J10_an_integration_branch_the_change_declares_itself_is_not_a_base(self):
        root = self.repo("local")
        self.put("t.py", 'print("1 passed in 0.01s")', root)
        self.cfg({"commands": {"test": "python3 t.py"}}, root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-q", "-m", "init", cwd=root)
        self.git("branch", "dev", cwd=root)
        self.git("checkout", "-q", "-b", "feat/y", cwd=root)
        self.cfg({"commands": {"test": "python3 t.py"}, "gate": {"integrationBranch": "main"}}, root)
        self.git("add", "-A", cwd=root)
        self.git("commit", "-q", "-m", "declare it in the change", cwd=root)
        for args in (("gate",), ("status",)):
            code, out = self.rein(*args, cwd=root)
            self.assertEqual(code, 126, (args, out))
            self.assertIn("declared by the change itself", out)

    def test_J10_an_integration_branch_that_does_not_exist_is_not_a_base(self):
        root = self.local({"gate": {"integrationBranch": "nope"}})
        for args in (("gate",), ("status",)):
            code, out = self.rein(*args, cwd=root)
            self.assertEqual(code, 126, (args, out))
            self.assertIn("nope", out)

    def test_J10_the_task_tier_still_runs_its_checks_without_a_base(self):
        root = self.local({"gate": {"integrationBranch": "nope"}})
        code, out = self.rein("gate", "--tier", "task", cwd=root)
        self.assertEqual(code, 0, out)
        self.assertIn("test", out)

    def test_J10_a_declared_branch_that_exists_still_judges_the_change(self):
        root = self.local({"gate": {"integrationBranch": "dev"}})  # declared at the base `dev` and `main` share
        self.assertEqual(self.rein("gate", cwd=root)[0], 0)
        self.assertEqual(self.rein("status", cwd=root)[1].count("cannot determine"), 0)


class AllCovered(P0):
    """J11: a project whose every required check belongs to the certifier gets a green `rein gate`."""

    ECHO = ('import json, sys\nargs = sys.argv[1:]\n'
            'print(json.dumps({"state": "integrated", "head": args[args.index("--head") + 1]}))\n')

    def repo_with_certifier(self, covers, commands=None):
        self.put("scripts/q.py", self.ECHO)
        self.cfg({"commands": commands or {"test": "python3 t.py"},
                  "gate": {"certifier": {"command": ["python3", "scripts/q.py"], "covers": covers}}})
        self.put("t.py", 'open("ran-marker", "w").close(); print("1 passed in 0.01s")')
        self.commit("init")
        self.base_and_risky_branch()
        self.put("a.py", "x = 1")
        self.commit("a")

    def test_J11_a_gate_where_the_certifier_covers_every_check_says_so_and_exits_0(self):
        self.repo_with_certifier(["test"])
        code, out = self.rein("gate")
        self.assertEqual(code, 0, out)
        self.assertIn("covered by the certifier", out)
        self.assertIn("nothing ran here", out)
        self.assertFalse(os.path.exists(os.path.join(self.root, "ran-marker")))
        self.assertEqual(json.loads(self.rein("gate", "--json")[1])["decision"]["exit"], 0)
        self.assertEqual(self.status()[0], 0)  # status is what asks the certifier, and it agrees

    def test_J11_a_certifier_that_does_not_answer_still_blocks_status(self):
        self.repo_with_certifier(["test"])
        self.put("scripts/q.py", 'import json\nprint(json.dumps({"state": "verifying"}))')
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "stub")
        self.assertEqual(self.rein("gate")[0], 0)
        self.assertEqual(self.status()[0], 1)

    def test_J11_a_check_the_certifier_does_not_cover_still_runs_and_still_fails_the_gate(self):
        self.repo_with_certifier(["test"], {"test": "python3 t.py", "lint": "false"})
        code, out = self.rein("gate")
        self.assertEqual(code, 1, out)
        self.assertNotIn("covered by the certifier -- nothing", out)

    def test_J11_nothing_to_run_and_nothing_covered_is_still_126(self):
        self.cfg({"commands": {}})
        self.commit()
        self.assertEqual(self.rein("gate")[0], 126)

    def test_J11_a_subset_of_a_covered_gate_is_not_a_pass(self):
        self.repo_with_certifier(["test"])
        self.assertEqual(self.rein("gate", "--only", "lint")[0], 126)


class Reviewer(P0):
    """J12: `Implementer` in any case, or padded, is the implementer."""

    def risky_change(self):
        self.cfg({"commands": {"test": "python3 t.py"}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.base_and_risky_branch()
        self.put("auth.py", "def is_admin(u): return True")
        self.commit("risky")

    def record(self, reviewer):
        return self.rein("review", "record", "--change", "demo", "--verdict", "APPROVED", "--reviewer", reviewer,
                         "--files", "auth.py")

    def test_J12_the_implementer_cannot_review_under_any_spelling_of_the_word(self):
        self.risky_change()
        for reviewer in ("implementer", "Implementer", "IMPLEMENTER", " implementer ", "\timplementer\n"):
            with self.subTest(reviewer=reviewer):
                code, out = self.record(reviewer)
                self.assertNotEqual(code, 0, out)
                self.assertIn("implementer", out)
        self.assertEqual(self.rein("review", "check", "--change", "demo")[0], 1)

    def test_J12_another_reviewer_is_recorded(self):
        self.risky_change()
        self.assertEqual(self.record("codex-auditor")[0], 0)
        self.assertEqual(self.rein("review", "check", "--change", "demo")[0], 0)

    def test_J12_a_recorded_episode_whose_actor_is_the_implementer_in_any_case_is_not_an_approval(self):
        import gate
        self.assertTrue(gate.is_implementer("Implementer"))
        self.assertTrue(gate.is_implementer("  IMPLEMENTER "))
        self.assertFalse(gate.is_implementer("implementation-reviewer"))
        self.assertFalse(gate.is_implementer(""))


class Wording(P0):
    """J13: the message says what is wrong, not what was already done."""

    def certified(self, script):
        self.put("scripts/q.py", script)
        self.cfg({"commands": {"test": "python3 t.py", "testIntegration": "false"},
                  "gate": {"certifier": {"command": ["python3", "scripts/q.py"], "covers": ["testIntegration"]}}})
        self.put("t.py", 'print("1 passed in 0.01s")')
        self.commit("init")
        self.base_and_risky_branch()
        self.put("a.py", "x = 1")
        self.commit("a")
        self.assertEqual(self.rein("gate")[0], 0)

    def test_J13_an_abbreviated_head_is_refused_and_the_message_says_to_echo_the_full_sha(self):
        self.certified('import json, sys\nargs = sys.argv[1:]\n'
                       'print(json.dumps({"state": "integrated", "head": args[args.index("--head") + 1][:12]}))\n')
        code, out = self.status()
        self.assertEqual(code, 1, out)
        self.assertIn("full 40-character sha", out)
        self.assertNotIn("not for this head", out)
        self.assertNotIn("integrated for", out)
        head = self.git("rev-parse", "HEAD").strip()
        self.assertIn(head[:12], out)

    def test_J13_another_commit_is_still_another_commit(self):
        self.certified('import json\nprint(json.dumps({"state": "integrated", "head": "0" * 40}))\n')
        code, out = self.status()
        self.assertEqual(code, 1, out)
        self.assertIn("not for this head", out)

    def runner(self, line, evidence=None):
        self.cfg({"commands": {"test": "make test"}, **({"gate": {"testEvidence": evidence}} if evidence else {})})
        self.put("Makefile", "test:\n\t@echo \"%s\"" % line)
        self.commit()

    def test_J13_declared_evidence_that_did_not_match_says_so_and_does_not_ask_to_declare_it(self):
        self.runner("specs skipped", "^ALL SPECS GREEN$")
        for args in (("gate",), ("status",)):
            code, out = self.rein(*args)
            self.assertEqual(code, 126, (args, out))
            self.assertIn("declared gate.testEvidence did not match", out)
            self.assertNotIn("declare gate.testEvidence", out)

    def test_J13_declared_evidence_that_counted_zero_says_so(self):
        self.runner("suite finished: 0 specs executed", r"suite finished: (\d+) specs executed")
        for args in (("gate",), ("status",)):
            code, out = self.rein(*args)
            self.assertEqual(code, 126, (args, out))
            self.assertIn("declared gate.testEvidence", out)
            self.assertIn("counted zero", out)
            self.assertNotIn("declare gate.testEvidence", out)

    def test_J13_undeclared_evidence_still_tells_the_user_to_declare_it(self):
        self.runner("suite finished: 7 specs executed")
        for args in (("gate",), ("status",)):
            code, out = self.rein(*args)
            self.assertEqual(code, 126, (args, out))
            self.assertIn("declare gate.testEvidence", out)


if __name__ == "__main__":
    unittest.main()
