"""No caller falls back to `develop` or `main`: the integration branch is declared, the remote's default, or the
checked-out branch, and when it is ambiguous every caller that cannot proceed without it refuses with the reason.

One test per call site of `integration_ready.resolve_branch`, all against a real repository whose remote has
`main` as its default while `origin/develop` exists (the shape of a repo that integrates on develop but is
hosted with main as its default) and which declares nothing.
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

import delivery  # noqa: E402
import integration_ready as ready  # noqa: E402
import quick_driver as qd  # noqa: E402
import ship  # noqa: E402
import ship_decide as sd  # noqa: E402
import ship_done  # noqa: E402
import ship_state as ss  # noqa: E402

REASON = "both main and develop exist on the remote; declare gate.integrationBranch"


def git(path, *args):
    return subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, check=True).stdout.strip()


class AmbiguousRepo(unittest.TestCase):
    """`main` is the remote's default and `origin/develop` exists; flow.config.json declares nothing."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = os.path.join(self.tmp.name, "api")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@e.x")
        git(self.repo, "config", "user.name", "t")
        git(self.repo, "config", "commit.gpgsign", "false")
        with open(os.path.join(self.repo, "a.txt"), "w", encoding="utf-8") as fh:
            fh.write("a\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "base")
        self.base = git(self.repo, "rev-parse", "HEAD")
        origin = os.path.join(self.tmp.name, "origin.git")
        subprocess.check_call(["git", "init", "--bare", "-q", origin], stderr=subprocess.DEVNULL)
        git(self.repo, "remote", "add", "origin", origin)
        git(self.repo, "push", "-q", "origin", "HEAD:refs/heads/main")
        git(self.repo, "push", "-q", "origin", "HEAD:refs/heads/develop")
        git(self.repo, "remote", "set-head", "origin", "main")

    def declare(self, **gate):
        with open(os.path.join(self.repo, "flow.config.json"), "w", encoding="utf-8") as fh:
            json.dump({"gate": gate}, fh)


class TestTheResolverItself(AmbiguousRepo):
    def test_it_refuses_to_choose(self):
        decided = ready.resolve_branch(self.repo)
        self.assertEqual((decided["name"], decided["source"], decided["reason"], decided["ref"]),
                         ("", "ambiguous", REASON, ""))

    def test_a_declared_branch_is_taken_and_nothing_else_falls_back_to_develop(self):
        declared = ready.resolve_branch(self.repo, {"gate": {"integrationBranch": "release"}})
        self.assertEqual((declared["name"], declared["source"]), ("release", "config"))
        self.assertEqual(ready.resolve_branch(self.repo, {})["name"], "")

    def test_no_constant_default_is_left(self):
        self.assertFalse(hasattr(ready, "DEFAULT_BRANCH"))
        self.assertFalse(hasattr(qd, "DEFAULT_BASE"))
        self.assertFalse(hasattr(ship_done, "DEFAULT_BASE"))
        self.assertFalse(hasattr(ship, "DEFAULT_BASE_REF"))


class TestIntegrationHandoff(AmbiguousRepo):
    def setUp(self):
        super().setUp()
        os.makedirs(os.path.join(self.repo, "scripts"))
        with open(os.path.join(self.repo, "scripts", "q.sh"), "w", encoding="utf-8") as fh:
            fh.write("exit 0\n")
        self.declare(certifier={"command": ["sh", "scripts/q.sh"], "covers": ["test"]})
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "handoff")
        git(self.repo, "push", "-q", "origin", "HEAD:refs/heads/main")
        self.sha = git(self.repo, "rev-parse", "HEAD")

    def test_the_handoff_is_unavailable_with_the_reason(self):
        command, why = ready.resolve(self.repo, self.sha)
        self.assertEqual(command, ())
        self.assertEqual(why, "no integration branch: " + REASON)

    def test_status_names_the_reason_too(self):
        payload, branch, why = ready.status(self.repo, self.sha, "c")
        self.assertEqual((payload, branch), (None, ""))
        self.assertIn(REASON, why)

    def test_declaring_the_branch_makes_it_available(self):
        self.declare(certifier={"command": ["sh", "scripts/q.sh"], "covers": ["test"]}, integrationBranch="main")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "declare")
        git(self.repo, "push", "-q", "origin", "HEAD:refs/heads/main")
        self.assertEqual(ready.resolve(self.repo, git(self.repo, "rev-parse", "HEAD")),
                         (("sh", "scripts/q.sh"), ""))


class TestDelivery(AmbiguousRepo):
    def test_ancestry_is_unknown_with_the_reason_never_integrated_on_a_guess(self):
        head = git(self.repo, "rev-parse", "HEAD")
        state, detail = delivery.repo_delivery(self.repo, head, "", "c", "reviewed")
        self.assertEqual(state, "reviewed")
        self.assertIn(REASON, detail)

    def test_contains_refuses_an_empty_branch(self):
        found, why = ready.contains(self.repo, self.base, "")
        self.assertIsNone(found)
        self.assertIn("no integration branch", why)


class TestShip(AmbiguousRepo):
    def driver(self, entry=None):
        drv = ship._Driver.__new__(ship._Driver)
        drv.state = ss.ShipState(change="c", plan_path="")
        drv.ctx = {"repos": {"api": {"path": self.repo, **(entry or {})}}, "default_repo": "api"}
        drv.cfg = sd.ShipConfig()
        drv.said = []
        drv.say = drv.said.append
        return drv

    def test_default_base_ref_refuses_with_the_reason(self):
        self.assertEqual(ship.default_base_ref(self.repo), ("", REASON))
        self.assertEqual(ship.default_base_ref("")[0], "")

    def test_default_base_ref_follows_the_declaration(self):
        self.declare(integrationBranch="develop")
        self.assertEqual(ship.default_base_ref(self.repo), ("origin/develop", ""))

    def test_orcas_own_base_ref_still_wins(self):
        drv = self.driver({"worktreeBaseRef": "origin/release"})
        self.assertEqual(drv.base_resolution("api"), ("origin/release", ""))

    def test_the_driver_has_no_base_when_ambiguous(self):
        drv = self.driver()
        self.assertEqual(drv.base_resolution("api"), ("", REASON))
        self.assertEqual(drv.base_ref("api"), "")

    def test_the_audit_guard_cannot_run_without_a_base(self):
        drv = self.driver()
        drv.dry_run = False
        drv.state.worktree_paths = {"api": self.repo}
        drv.root = self.repo
        drv.root_protected = lambda: []
        snapshot = drv.audit_guard_snapshot("api")
        self.assertIn("guard could not run: no integration base for api", snapshot["error"])
        self.assertIn(REASON, snapshot["error"])

    def test_the_audit_does_not_diff_against_a_guess(self):
        drv = self.driver()
        drv.state.worktrees = {"api": "wt-1"}
        drv.state.worktree_paths = {"api": self.repo}
        result = drv.compute_changes()
        self.assertIsInstance(result, sd.ChangesFailed)
        self.assertIn("no integration base to diff against", result.error)
        self.assertIn(REASON, result.error)

    def test_a_task_gate_is_a_setup_problem_not_a_pass(self):
        drv = self.driver()
        task = ss.TaskState(id="T1", repo="api", deps=[], human_review=False, verification="",
                            type="implementation", status="gating", dispatch_id="d1")
        drv.state.tasks[task.id] = task
        drv.state.worktree_paths = {"api": self.repo}
        drv.root = self.repo
        drv.dry_run = True
        drv.gate_runner = lambda *a, **k: self.fail("a gate must not run without a base")
        drv.worktree_env = lambda repo, path: {}
        drv.root_protected = lambda: []
        verdict = drv.task_gate_job(sd.RunGate(task.id))()
        self.assertEqual(verdict.exit_code, 126)
        self.assertIn("no integration base for api", verdict.reason)
        self.assertIn(REASON, verdict.reason)


class TestShipDone(AmbiguousRepo):
    def run_git(self, path, *args):
        return qd.run_git(path, *args)

    def test_a_worktree_with_no_orca_base_is_refused_with_the_reason(self):
        base, why = ship_done._base_name(None, self.run_git, self.repo)
        self.assertEqual((base, why), ("", REASON))

    def test_orcas_base_is_used_when_it_names_one(self):
        base, why = ship_done._base_name({"worktreeBaseRef": "origin/release"}, self.run_git, self.repo)
        self.assertEqual((base, why), ("release", ""))

    def test_the_integration_branch_is_never_the_worktrees_own_branch(self):
        lone = os.path.join(self.tmp.name, "lone")
        os.makedirs(lone)
        git(lone, "init", "-q", "-b", "quick-fix")
        base, why = ship_done._integration_name(lone, self.run_git)
        self.assertEqual(base, "")
        self.assertIn("declare gate.integrationBranch", why)

    def test_a_declared_branch_is_the_base(self):
        self.declare(integrationBranch="develop")
        self.assertEqual(ship_done._base_name(None, self.run_git, self.repo), ("develop", ""))

    def test_a_missing_remote_branch_is_checked_against_the_declared_integration_branch_only(self):
        self.declare(integrationBranch="develop")
        notes = []
        fetched = []

        def fetch(path, branch):
            fetched.append(branch)
            return 0, ""

        base, why = ship_done._resolve_base(self.repo, "quick-gone", self.run_git, fetch, True, notes)
        self.assertEqual((base, why), ("develop", ""))
        self.assertEqual(fetched, ["quick-gone", "develop"])
        self.assertIn("checked against origin/develop instead", notes[0])

    def test_without_a_declaration_the_fallback_gives_up_instead_of_guessing(self):
        base, why = ship_done._resolve_base(self.repo, "quick-gone", self.run_git, lambda p, b: (1, "no such branch"),
                                            True, [])
        self.assertEqual(base, "")
        self.assertIn("cannot fetch origin/quick-gone", why)


class TestQuickClose(AmbiguousRepo):
    def test_a_record_without_a_base_is_kept_not_closed_against_a_guess(self):
        # `rein quick close` takes the base from the record; one without it has nothing to verify against.
        from orca_client import OrcaClient
        from test_ship_done import FakeOrca
        path = os.path.join(self.tmp.name, "quick-x")
        git(self.repo, "worktree", "add", "-q", "-b", "quick-x", path, "origin/develop")
        os.makedirs(os.path.join(path, ".rein"))
        with open(os.path.join(path, ".rein", "quick.json"), "w", encoding="utf-8") as fh:
            json.dump({"base_sha": "0" * 40}, fh)
        said = []
        code = ship_done.run_quick_close(path, OrcaClient(executable="ORCA", runner=FakeOrca()),
                                         cwd=self.tmp.name, say=said.append)
        self.assertEqual(code, 1)
        self.assertTrue(any("names no base branch" in line for line in said), said)


if __name__ == "__main__":
    unittest.main()
