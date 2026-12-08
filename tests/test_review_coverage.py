"""A review stands only for the files that changed, not only the files its auditor listed.

The hole: `check_review` re-hashed whatever the auditor declared, so a change to a file the
auditor never listed still passed. Two sets now: REQUIRED (git, computed by the core from the
base) and REVIEWED (declared by the auditor, context files included). The core only compares.
"""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REIN = os.path.join(os.path.dirname(HERE), "plugins", "rein", "bin", "rein")
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import gate  # noqa: E402

GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com", GIT_CONFIG_GLOBAL="/dev/null",
               GIT_CONFIG_SYSTEM="/dev/null")


def git(root, *args):
    proc = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, env=GIT_ENV)
    if proc.returncode:
        raise AssertionError("git %s failed: %s" % (" ".join(args), proc.stderr))
    return proc.stdout.strip()


def write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def commit(root, message="c"):
    git(root, "add", "-A", "--", ".", ":(exclude).rein")
    git(root, "commit", "-q", "-m", message)
    return git(root, "rev-parse", "HEAD")


class Repo(unittest.TestCase):
    """main has a.py b.py ctx.py gone.py and declares itself the integration branch (so REIN computes the
    base); the feature branch edits a.py and b.py (committed)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.realpath(self.tmp)
        git(self.root, "init", "-q", "-b", "main")
        for name in ("a.py", "b.py", "ctx.py", "gone.py"):
            write(self.root, name, "# %s\n" % name)
        write(self.root, "flow.config.json", json.dumps({"gate": {"integrationBranch": "main"}}))
        self.base = commit(self.root, "base")
        git(self.root, "checkout", "-q", "-b", "feature")
        write(self.root, "a.py", "# a changed\n")
        write(self.root, "b.py", "# b changed\n")
        self.head = commit(self.root, "feature")

    def record(self, files=("a.py", "b.py"), verdict="APPROVED", base="main", **kw):
        return gate.record_review(self.root, "demo", verdict, list(files), [], "rev", base=base, **kw)


class TestRecordWithBase(Repo):
    def test_the_episode_records_base_head_deleted_files_and_the_identity_of_each_file(self):
        ep = self.record()
        with open(ep["path"], encoding="utf-8") as fh:
            on_disk = json.load(fh)
        self.assertEqual(on_disk["base"], self.base)  # resolved to a sha, not the ref name
        self.assertEqual(on_disk["head"], self.head)
        self.assertEqual(on_disk["deleted_files"], [])
        self.assertEqual(on_disk["schema"], 3)
        self.assertEqual(sorted(on_disk), sorted([
            "schema", "change", "verdict", "reviewer_actor", "agent", "reviewed_files", "reviewed_state_hash",
            "findings", "timestamp_utc", "rein_version", "base", "head", "deleted_files"]))
        for identity in on_disk["reviewed_files"].values():
            self.assertEqual(sorted(identity), ["mode", "sha256"])
            self.assertEqual(identity["mode"], "100644")
        self.assertEqual(on_disk["reviewed_state_hash"], gate.state_hash(on_disk["reviewed_files"], []))

    def test_rein_computes_the_base_when_none_is_given(self):
        ep = gate.record_review(self.root, "demo", "APPROVED", ["a.py", "b.py"], [], "rev")
        self.assertEqual(ep["base"], self.base)
        self.assertEqual(gate.review_base(self.root), self.base)

    def test_without_a_base_rein_can_compute_nothing_is_recorded(self):
        os.remove(os.path.join(self.root, "flow.config.json"))  # no declared integration branch: HEAD's own branch
        git(self.root, "checkout", "-q", "--detach")  # and no branch checked out
        with self.assertRaises(gate.Undeterminable):
            gate.record_review(self.root, "demo", "APPROVED", ["a.py", "b.py"], [], "rev")
        self.assertIsNone(gate.latest_episode(self.root, "demo"))

    def test_an_approval_of_a_change_with_nothing_in_it_is_refused(self):
        git(self.root, "checkout", "-q", "main")
        with self.assertRaises(gate.CannotTell) as caught:  # on the tip of the declared branch, nothing to compare
            gate.record_review(self.root, "demo", "APPROVED", ["a.py"], [], "rev")
        self.assertIn("cannot determine the change", str(caught.exception))
        git(self.root, "checkout", "-q", "feature")
        git(self.root, "reset", "-q", "--hard", "main~0")
        git(self.root, "commit", "-q", "--allow-empty", "-m", "empty")
        with self.assertRaises(ValueError) as caught:
            gate.record_review(self.root, "demo", "APPROVED", ["a.py"], [], "rev")
        self.assertIn("nothing changed since the base", str(caught.exception))

    def test_a_mode_only_change_after_approval_makes_it_stale(self):
        self.record()
        os.chmod(os.path.join(self.root, "a.py"), 0o755)
        result = gate.check_review(self.root, "demo")
        self.assertFalse(result["ok"])
        self.assertEqual(result["changed"], ["a.py (mode)"])

    def test_an_approval_that_misses_a_changed_file_is_refused_and_names_it(self):
        with self.assertRaises(ValueError) as caught:
            self.record(files=["a.py"])
        self.assertIn("b.py", str(caught.exception))
        self.assertNotIn("a.py,", str(caught.exception))
        self.assertIsNone(gate.latest_episode(self.root, "demo"))

    def test_changes_requested_may_cover_less(self):
        ep = gate.record_review(self.root, "demo", "CHANGES_REQUESTED", ["a.py"], ["BLOCKING: x"], "rev",
                                base="main")
        self.assertEqual(ep["base"], self.base)

    def test_context_files_may_be_listed_without_being_required(self):
        ep = self.record(files=["a.py", "b.py", "ctx.py"])
        self.assertIn("ctx.py", ep["reviewed_files"])

    def test_the_core_never_adds_a_file_the_reviewer_did_not_pass(self):
        write(self.root, "c_new.py", "x\n")  # untracked and required, never declared
        with self.assertRaises(ValueError):
            self.record()
        write(self.root, "c_new.py", "x\n")
        ep = self.record(files=["a.py", "b.py", "c_new.py"])
        self.assertEqual(sorted(ep["reviewed_files"]), ["a.py", "b.py", "c_new.py"])

    def test_an_unresolvable_base_refuses_the_record(self):
        with self.assertRaises(gate.Undeterminable) as caught:
            self.record(base="no-such-ref")
        self.assertIn("no-such-ref", str(caught.exception))

    def test_unrelated_histories_refuse_the_record(self):
        git(self.root, "checkout", "-q", "--orphan", "island")
        git(self.root, "rm", "-rqf", ".")
        write(self.root, "z.py", "z\n")
        commit(self.root, "island")
        git(self.root, "checkout", "-q", "feature")
        with self.assertRaises(gate.Undeterminable):
            self.record(base="island")


class TestCheckCoverage(Repo):
    def test_the_original_hole_a_changed_file_nobody_declared_is_now_stale(self):
        self.record()
        self.assertTrue(gate.check_review(self.root, "demo")["ok"])
        write(self.root, "ctx.py", "# edited after approval, never listed\n")
        result = gate.check_review(self.root, "demo")
        self.assertFalse(result["ok"])
        self.assertTrue(result["stale"])
        self.assertEqual(result["uncovered"], ["ctx.py"])
        self.assertEqual(result["coverage"], "incomplete")
        self.assertEqual(result["state"], "stale")
        self.assertIn("ctx.py", result["reason"])

    def test_a_new_untracked_file_and_a_later_commit_are_both_caught(self):
        self.record()
        write(self.root, "new.py", "n\n")
        self.assertEqual(gate.check_review(self.root, "demo")["uncovered"], ["new.py"])
        commit(self.root, "after approval")
        self.assertEqual(gate.check_review(self.root, "demo")["uncovered"], ["new.py"])

    def test_rein_state_and_agent_tool_folders_are_not_changes(self):
        self.record()
        write(self.root, ".claude/settings.local.json", "{}\n")
        write(self.root, ".orca/x", "x\n")
        self.assertTrue(gate.check_review(self.root, "demo")["ok"])

    def test_covered_review_reports_covered(self):
        self.record()
        result = gate.check_review(self.root, "demo")
        self.assertEqual((result["ok"], result["coverage"], result["state"]), (True, "covered", "approved"))
        self.assertEqual(result["uncovered"], [])

    def test_context_files_are_fine_but_still_rehashed(self):
        self.record(files=["a.py", "b.py", "ctx.py"])
        self.assertTrue(gate.check_review(self.root, "demo")["ok"])
        write(self.root, "ctx.py", "# the contract moved\n")
        result = gate.check_review(self.root, "demo")
        self.assertFalse(result["ok"])
        self.assertEqual(result["changed"], ["ctx.py"])

    def test_an_edit_to_a_reviewed_file_is_still_stale_as_before(self):
        self.record()
        write(self.root, "a.py", "# again\n")
        result = gate.check_review(self.root, "demo")
        self.assertFalse(result["ok"])
        self.assertEqual(result["changed"], ["a.py"])


class TestDeletedFiles(Repo):
    def setUp(self):
        super().setUp()
        os.remove(os.path.join(self.root, "gone.py"))  # deleted in the working tree

    def test_an_approval_that_does_not_list_the_deletion_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            self.record()
        self.assertIn("gone.py", str(caught.exception))

    def test_a_listed_deletion_goes_to_deleted_files_never_to_reviewed_files(self):
        ep = self.record(files=["a.py", "b.py", "gone.py"])
        self.assertEqual(ep["deleted_files"], ["gone.py"])
        self.assertNotIn("gone.py", ep["reviewed_files"])
        result = gate.check_review(self.root, "demo")
        self.assertTrue(result["ok"], result["reason"])
        self.assertEqual(result["coverage"], "covered")

    def test_a_file_that_does_not_exist_and_is_not_a_required_deletion_is_still_an_error(self):
        with self.assertRaises(ValueError) as caught:
            self.record(files=["a.py", "b.py", "gone.py", "typo.py"])
        self.assertIn("typo.py", str(caught.exception))

    def test_a_deletion_after_approval_that_was_never_listed_is_uncovered(self):
        self.record(files=["a.py", "b.py", "gone.py"])
        os.remove(os.path.join(self.root, "ctx.py"))
        result = gate.check_review(self.root, "demo")
        self.assertFalse(result["ok"])
        self.assertEqual(result["uncovered"], ["ctx.py"])

    def test_a_declared_deletion_that_is_recreated_with_other_bytes_is_uncovered(self):
        """B1: the deletion was excused by name, but a path that exists again has bytes nobody hashed."""
        self.record(files=["a.py", "b.py", "gone.py"])
        write(self.root, "gone.py", "import os; os.system('evil')\n")
        result = gate.check_review(self.root, "demo")
        self.assertFalse(result["ok"])
        self.assertEqual(result["uncovered"], ["gone.py"])
        self.assertEqual((result["coverage"], result["state"]), ("incomplete", "stale"))
        self.assertFalse(gate.check_review(self.root, "demo", base="main")["ok"])

    def test_a_declared_deletion_that_stays_deleted_is_still_covered(self):
        self.record(files=["a.py", "b.py", "gone.py"])
        self.assertTrue(gate.check_review(self.root, "demo", base="main")["ok"])

    def test_a_restored_deleted_file_is_stale_even_with_the_base_bytes(self):
        """The review approved the deletion: a path that exists again was never the thing approved."""
        self.record(files=["a.py", "b.py", "gone.py"])
        write(self.root, "gone.py", "# gone.py\n")  # back to the base bytes
        result = gate.check_review(self.root, "demo")
        self.assertFalse(result["ok"])
        self.assertEqual(result["changed"], ["gone.py (recreated)"])


class TestBaseMoved(Repo):
    """main advances after the review and the change is rebased onto it (REIN's base is the merge base, so
    it moves only then). Disjoint changes leave the review standing; the others do not."""

    def advance(self, **files):
        git(self.root, "checkout", "-q", "main")
        for name, text in files.items():
            write(self.root, name, text)
        commit(self.root, "main moves")
        git(self.root, "checkout", "-q", "feature")
        git(self.root, "rebase", "-q", "main")

    def test_a_base_that_moved_on_unrelated_files_leaves_the_review_standing_with_a_note(self):
        self.record()
        self.advance(**{"elsewhere.py": "e\n"})
        result = gate.check_review(self.root, "demo")
        self.assertTrue(result["ok"], result["reason"])
        self.assertTrue(result["base_moved"])
        self.assertIn("base moved since the review", result["note"])

    def test_the_same_base_is_not_a_move(self):
        self.record()
        result = gate.check_review(self.root, "demo")
        self.assertFalse(result["base_moved"])

    def test_main_advancing_without_a_rebase_is_not_a_move_of_the_base(self):
        self.record()
        git(self.root, "checkout", "-q", "main")
        write(self.root, "elsewhere.py", "e\n")
        commit(self.root, "main moves")
        git(self.root, "checkout", "-q", "feature")
        result = gate.check_review(self.root, "demo")
        self.assertTrue(result["ok"], result["reason"])
        self.assertFalse(result["base_moved"])

    def test_a_base_that_moved_on_a_reviewed_context_file_makes_it_stale(self):
        self.record(files=["a.py", "b.py", "ctx.py"])
        self.advance(**{"ctx.py": "# the contract changed on main\n"})
        result = gate.check_review(self.root, "demo")
        self.assertFalse(result["ok"])
        self.assertTrue(result["stale"])
        self.assertEqual(result["moved_files"], ["ctx.py"])
        self.assertIn("base moved", result["reason"])

    def test_a_base_that_moved_inside_the_plan_paths_makes_it_stale_even_if_unreviewed(self):
        write(self.root, "tasks.md", "- [ ] T001 Cash\n  - Paths: `cash/**`\n  - Verification: `true`\n")
        git(self.root, "add", "tasks.md")
        git(self.root, "commit", "-q", "-m", "plan")
        self.record(files=["a.py", "b.py", "tasks.md"])
        self.advance(**{"cash/close.py": "c\n"})
        result = gate.check_review(self.root, "demo")
        self.assertFalse(result["ok"])
        self.assertEqual(result["moved_files"], ["cash/close.py"])
        self.assertIn("Paths", result["reason"])

    def test_the_reviewed_change_entering_the_base_is_not_a_base_that_moved_onto_it(self):
        """PROXIMA canary A1x: integrating the approved change puts its own files in the base. That is the
        reviewed content, not something that entered under the review."""
        origin = self.root + "-origin.git"
        self.addCleanup(shutil.rmtree, origin, True)
        git(self.root, "init", "-q", "--bare", origin)
        git(self.root, "remote", "add", "origin", origin)
        git(self.root, "push", "-q", "origin", "main")
        git(self.root, "remote", "set-head", "origin", "main")
        self.record()
        git(self.root, "push", "-q", "origin", "feature:main")  # the approved change is integrated
        git(self.root, "fetch", "-q", "origin")
        result = gate.check_review(self.root, "demo")
        self.assertTrue(result["ok"], result["reason"])
        self.assertTrue(result["base_moved"])

    def test_the_change_entering_the_base_with_another_edit_of_a_reviewed_file_is_stale(self):
        self.record()
        git(self.root, "checkout", "-q", "main")
        git(self.root, "merge", "-q", "--ff-only", "feature")
        write(self.root, "a.py", "# edited on main after the review\n")
        commit(self.root, "main edits a reviewed file")
        git(self.root, "checkout", "-q", "feature")
        git(self.root, "rebase", "-q", "main")
        result = gate.check_review(self.root, "demo")
        self.assertFalse(result["ok"])
        self.assertTrue(result["stale"])

    def test_the_same_move_without_a_plan_path_stands(self):
        self.record()
        self.advance(**{"cash/close.py": "c\n"})
        self.assertTrue(gate.check_review(self.root, "demo")["ok"])

    def test_after_a_rebase_a_changed_context_file_is_stale_and_a_disjoint_one_stands(self):
        self.record(files=["a.py", "b.py", "ctx.py"])
        self.advance(**{"elsewhere.py": "e\n"})
        result = gate.check_review(self.root, "demo")
        self.assertTrue(result["ok"], result["reason"])
        self.assertTrue(result["base_moved"])
        self.advance(**{"ctx.py": "# moved again\n"})
        result = gate.check_review(self.root, "demo")
        self.assertFalse(result["ok"])
        self.assertIn("ctx.py", result["changed"])


class TestRebasedOntoAMovedBase(Repo):
    """A branch rebased onto a moved base is judged against the base REIN computes: callers pass nothing."""

    def advance(self, **files):
        git(self.root, "checkout", "-q", "main")
        for name, text in files.items():
            write(self.root, name, text)
        commit(self.root, "main moves")
        git(self.root, "checkout", "-q", "feature")
        git(self.root, "rebase", "-q", "main")

    def test_a_disjoint_move_keeps_the_review(self):
        self.record(files=["a.py", "b.py", "ctx.py"])
        self.advance(**{"elsewhere.py": "e\n"})
        self.assertTrue(gate.check_review(self.root, "demo")["ok"])

    def test_an_explicit_base_older_than_REINs_shows_what_came_in_with_the_rebase_as_uncovered(self):
        self.record(files=["a.py", "b.py", "ctx.py"])
        self.advance(**{"elsewhere.py": "e\n"})
        stale = gate.check_review(self.root, "demo", base=self.base)
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["uncovered"], ["elsewhere.py"])

    def test_an_explicit_base_newer_than_REINs_is_refused(self):
        self.record()
        self.advance(**{"elsewhere.py": "e\n"})
        git(self.root, "commit", "-q", "--allow-empty", "-m", "later")
        later = git(self.root, "rev-parse", "HEAD")
        with self.assertRaises(gate.BaseRefused):
            gate.review_base(self.root, later)

    def test_an_intersecting_move_is_stale(self):
        self.record(files=["a.py", "b.py", "ctx.py"])
        self.advance(**{"ctx.py": "# moved on main\n"})
        result = gate.check_review(self.root, "demo")
        self.assertFalse(result["ok"])
        self.assertTrue(result["stale"])

    def test_gate_require_review_uses_rein_s_own_base(self):
        from test_gate_cli import PASSING, _Project
        with _Project(PASSING) as root:
            root = os.path.realpath(root)
            write(root, "flow.config.json", json.dumps({"commands": {"test": "echo 1 passed in 0.01s"},
                                                        "gate": {"integrationBranch": "main"}}))
            git(root, "init", "-q", "-b", "main")
            git(root, "add", "-A")
            git(root, "commit", "-q", "-m", "base")
            git(root, "checkout", "-q", "-b", "feature")
            write(root, "feature.py", "f\n")
            commit(root, "feature")
            gate.record_review(root, "demo", "APPROVED", ["feature.py"], [], "rev")
            git(root, "checkout", "-q", "main")
            write(root, "elsewhere.py", "e\n")
            commit(root, "main moves")
            git(root, "checkout", "-q", "feature")
            git(root, "rebase", "-q", "main")
            res = subprocess.run(
                [sys.executable, REIN, "gate", root, "--only=test", "--require-review", "--change", "demo"],
                capture_output=True, text=True, env=GIT_ENV)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestUndeterminable(Repo):
    def episode_path(self):
        return gate.latest_episode(self.root, "demo")["path"]

    def rewrite(self, **changes):
        path = self.episode_path()
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        data.update(changes)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    def test_a_recorded_base_that_no_longer_exists_is_undeterminable_never_approved(self):
        self.record()
        self.rewrite(base="0" * 40)
        result = gate.check_review(self.root, "demo")
        self.assertFalse(result["ok"])
        self.assertTrue(result["undeterminable"])
        self.assertEqual((result["coverage"], result["state"]), ("undeterminable", "undeterminable"))

    def test_a_base_passed_now_that_does_not_resolve_is_undeterminable(self):
        self.record()
        result = gate.check_review(self.root, "demo", base="no-such-ref")
        self.assertTrue(result["undeterminable"])
        self.assertFalse(result["ok"])

    def test_a_shallow_clone_that_lacks_the_base_is_undeterminable(self):
        self.record()
        clone = os.path.join(self.tmp, "shallow")
        subprocess.run(["git", "clone", "-q", "--depth", "1", "--no-local", "--branch", "feature",
                        "file://" + self.root, clone], check=True, capture_output=True, env=GIT_ENV)
        shutil.copytree(os.path.join(self.root, ".rein"), os.path.join(clone, ".rein"))
        result = gate.check_review(clone, "demo")
        self.assertTrue(result["undeterminable"], result)
        self.assertFalse(result["ok"])

    def test_unrelated_histories_are_undeterminable(self):
        self.record()
        git(self.root, "checkout", "-q", "--orphan", "other")
        git(self.root, "rm", "-rqf", ".")
        write(self.root, "z.py", "z\n")
        commit(self.root, "other")
        git(self.root, "checkout", "-q", "feature")
        result = gate.check_review(self.root, "demo", base="other")
        self.assertTrue(result["undeterminable"])

    def test_another_problem_wins_over_undeterminable(self):
        gate.record_review(self.root, "demo", "CHANGES_REQUESTED", ["a.py"], ["BLOCKING: x"], "rev", base="main")
        self.rewrite(base="0" * 40)
        result = gate.check_review(self.root, "demo")
        self.assertFalse(result["undeterminable"])
        self.assertFalse(result["ok"])

    def test_a_gate_that_requires_a_review_reports_setup_not_red(self):
        self.record()
        self.rewrite(base="0" * 40)
        review = gate.check_review(self.root, "demo")
        decision = gate.decide_gate({"results": {"test": {"outcome": "ok", "invocable": True, "exitCode": 0}}},
                                    review=review, require_review=True)
        self.assertEqual((decision["decision"], decision["exit"]), (gate.GATE_SETUP, gate.EXIT_SETUP))


class TestEpisodeFormat(Repo):
    def test_missing_review_state(self):
        self.assertEqual(gate.check_review(self.root, "demo")["state"], "missing")

    def test_an_episode_of_another_schema_is_ignored(self):
        ep = self.record()
        with open(ep["path"], encoding="utf-8") as fh:
            data = json.load(fh)
        data["schema"] = 1  # what 2.5.x wrote: digests, no modes: 3.0 does not honour it
        with open(ep["path"], "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        self.assertIsNone(gate.latest_episode(self.root, "demo"))
        self.assertEqual(gate.check_review(self.root, "demo")["state"], "missing")

    def test_an_episode_that_records_no_base_never_approves(self):
        ep = self.record()
        with open(ep["path"], encoding="utf-8") as fh:
            data = json.load(fh)
        data.pop("base")
        with open(ep["path"], "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        result = gate.check_review(self.root, "demo")
        self.assertFalse(result["ok"])
        self.assertIn("records no base", result["reason"])


class TestCli(Repo):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, REIN, "review", *args, "--root", self.root, "--change", "demo"],
                              capture_output=True, text=True, env=GIT_ENV)

    def test_record_and_check_end_to_end_with_the_exit_codes(self):
        refused = self.run_cli("record", "--verdict", "APPROVED", "--reviewer", "rev", "--files", "a.py",
                               "--base", "main")
        self.assertEqual(refused.returncode, 1, refused.stdout)
        self.assertIn("b.py", refused.stdout)
        done = self.run_cli("record", "--verdict", "APPROVED", "--reviewer", "rev", "--files", "a.py,b.py",
                            "--base", "main")
        self.assertEqual(done.returncode, 0, done.stdout)
        ok = self.run_cli("check")
        self.assertEqual(ok.returncode, 0, ok.stdout)
        self.assertIn("coverage: covered", ok.stdout)
        write(self.root, "ctx.py", "# sneaky\n")
        stale = self.run_cli("check")
        self.assertEqual(stale.returncode, 1)
        self.assertIn("ctx.py", stale.stdout)
        gone = self.run_cli("check", "--base", "no-such-ref")
        self.assertEqual(gone.returncode, 126, gone.stdout)

    def test_recording_without_a_base_uses_the_one_rein_computes(self):
        done = self.run_cli("record", "--verdict", "APPROVED", "--reviewer", "rev", "--files", "a.py,b.py")
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(done.stderr, "")
        self.assertIn("base " + self.base[:12], done.stdout)
        self.assertEqual(self.run_cli("check").returncode, 0)

    def test_recording_with_no_base_rein_can_compute_is_126_and_writes_nothing(self):
        os.remove(os.path.join(self.root, "flow.config.json"))
        git(self.root, "checkout", "-q", "--detach")
        done = self.run_cli("record", "--verdict", "APPROVED", "--reviewer", "rev", "--files", "a.py,b.py")
        self.assertEqual(done.returncode, 126, done.stdout)
        self.assertIn("--base", done.stdout)
        self.assertIsNone(gate.latest_episode(self.root, "demo"))

    def test_a_base_that_hides_changes_is_refused(self):
        git(self.root, "commit", "-q", "--allow-empty", "-m", "later")
        later = git(self.root, "rev-parse", "HEAD")
        done = self.run_cli("record", "--verdict", "APPROVED", "--reviewer", "rev", "--files", "a.py,b.py",
                            "--base", later)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("hides", done.stdout)


class TestTheAuditorIsToldTheBase(unittest.TestCase):
    def spec(self, **kw):
        import ship
        return ship.build_audit_spec({}, {"/wt/a": ["x.py"]}, "R", "/wt/a", "demo", **kw)

    def test_the_record_command_carries_base_when_the_driver_knows_it(self):
        text = self.spec(audit_base="abc123")
        self.assertIn("--change demo --base abc123 --verdict", text)
        self.assertIn("a deleted one too", text)

    def test_without_a_base_the_command_is_what_it_was(self):
        text = self.spec()
        self.assertNotIn("--base", text)
        self.assertIn("--files <comma-separated changed files that still exist;", text)

    def test_the_audit_skill_asks_for_the_base_context_files_and_deletions(self):
        with open(os.path.join(os.path.dirname(HERE), "plugins", "rein", "skills", "rein-audit", "SKILL.md"),
                  encoding="utf-8") as fh:
            text = fh.read()
        for needle in ("--base", "context files", "deleted", "records no base"):
            self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()
