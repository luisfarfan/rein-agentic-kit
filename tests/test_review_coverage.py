"""A review stands only for the files that changed, not only the files its auditor listed.

The hole: `check_review` re-hashed whatever the auditor declared, so a change to a file the
auditor never listed still passed. Two sets now: REQUIRED (git, computed by the core from the
base) and REVIEWED (declared by the auditor, context files included). The core only compares.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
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


def make_legacy(episode):
    """What REIN 2.5.2 wrote: no `rein_version`, no base (the only episodes allowed to be 'unverified')."""
    with open(episode["path"], encoding="utf-8") as fh:
        data = json.load(fh)
    data.pop("rein_version", None)
    with open(episode["path"], "w", encoding="utf-8") as fh:
        json.dump(data, fh)


class Repo(unittest.TestCase):
    """main has a.py b.py ctx.py gone.py; the feature branch edits a.py and b.py (committed)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.realpath(self.tmp)
        git(self.root, "init", "-q", "-b", "main")
        for name in ("a.py", "b.py", "ctx.py", "gone.py"):
            write(self.root, name, "# %s\n" % name)
        self.base = commit(self.root, "base")
        git(self.root, "checkout", "-q", "-b", "feature")
        write(self.root, "a.py", "# a changed\n")
        write(self.root, "b.py", "# b changed\n")
        self.head = commit(self.root, "feature")

    def record(self, files=("a.py", "b.py"), verdict="APPROVED", base="main", **kw):
        return gate.record_review(self.root, "demo", verdict, list(files), [], "rev", base=base, **kw)


class TestRecordWithBase(Repo):
    def test_the_episode_gains_base_head_and_deleted_files_and_keeps_every_existing_key(self):
        ep = self.record()
        with open(ep["path"], encoding="utf-8") as fh:
            on_disk = json.load(fh)
        self.assertEqual(on_disk["base"], self.base)  # resolved to a sha, not the ref name
        self.assertEqual(on_disk["head"], self.head)
        self.assertEqual(on_disk["deleted_files"], [])
        self.assertEqual(on_disk["schema"], 1)
        self.assertEqual(sorted(set(on_disk) - {"base", "head", "deleted_files"}), sorted([
            "schema", "change", "verdict", "reviewer_actor", "agent", "reviewed_files", "reviewed_state_hash",
            "findings", "timestamp_utc", "rein_version"]))
        self.assertEqual(on_disk["reviewed_state_hash"], gate.state_hash(on_disk["reviewed_files"]))

    def test_without_a_base_the_episode_has_exactly_the_old_keys(self):
        ep = gate.record_review(self.root, "demo", "APPROVED", ["a.py"], [], "rev")
        for key in ("base", "head", "deleted_files"):
            self.assertNotIn(key, ep)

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
        with self.assertRaises(ValueError) as caught:
            self.record(base="no-such-ref")
        self.assertIn("no-such-ref", str(caught.exception))

    def test_unrelated_histories_refuse_the_record(self):
        git(self.root, "checkout", "-q", "--orphan", "island")
        git(self.root, "rm", "-rqf", ".")
        write(self.root, "z.py", "z\n")
        commit(self.root, "island")
        git(self.root, "checkout", "-q", "feature")
        with self.assertRaises(ValueError):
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

    def test_the_same_edit_was_invisible_to_a_legacy_episode(self):
        make_legacy(gate.record_review(self.root, "demo", "APPROVED", ["a.py", "b.py"], [], "rev"))
        write(self.root, "ctx.py", "# edited, never listed\n")
        result = gate.check_review(self.root, "demo")
        self.assertTrue(result["ok"])  # today's behaviour, kept
        self.assertEqual(result["coverage"], "unverified")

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

    def test_an_explicit_base_gives_a_legacy_episode_a_coverage_verdict(self):
        make_legacy(gate.record_review(self.root, "demo", "APPROVED", ["a.py"], [], "rev"))
        result = gate.check_review(self.root, "demo", base="main")
        self.assertFalse(result["ok"])
        self.assertEqual(result["uncovered"], ["b.py"])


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

    def test_a_restored_deleted_file_is_an_ordinary_unchanged_file(self):
        self.record(files=["a.py", "b.py", "gone.py"])
        write(self.root, "gone.py", "# gone.py\n")  # back to the base bytes: nothing changed
        self.assertTrue(gate.check_review(self.root, "demo")["ok"])


class TestBaseMoved(Repo):
    """main advances after the review. Disjoint changes leave the review standing; the others do not."""

    def advance(self, **files):
        git(self.root, "checkout", "-q", "main")
        for name, text in files.items():
            write(self.root, name, text)
        commit(self.root, "main moves")
        git(self.root, "checkout", "-q", "feature")

    def test_a_base_that_moved_on_unrelated_files_leaves_the_review_standing_with_a_note(self):
        self.record()
        self.advance(**{"elsewhere.py": "e\n"})
        result = gate.check_review(self.root, "demo", base="main")
        self.assertTrue(result["ok"], result["reason"])
        self.assertTrue(result["base_moved"])
        self.assertIn("base moved since the review", result["note"])

    def test_the_same_base_is_not_a_move(self):
        self.record()
        result = gate.check_review(self.root, "demo", base="main")
        self.assertFalse(result["base_moved"])

    def test_a_base_that_moved_on_a_reviewed_context_file_makes_it_stale(self):
        self.record(files=["a.py", "b.py", "ctx.py"])
        self.advance(**{"ctx.py": "# the contract changed on main\n"})
        result = gate.check_review(self.root, "demo", base="main")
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
        result = gate.check_review(self.root, "demo", base="main")
        self.assertFalse(result["ok"])
        self.assertEqual(result["moved_files"], ["cash/close.py"])
        self.assertIn("Paths", result["reason"])

    def test_the_same_move_without_a_plan_path_stands(self):
        self.record()
        self.advance(**{"cash/close.py": "c\n"})
        self.assertTrue(gate.check_review(self.root, "demo", base="main")["ok"])

    def test_after_a_rebase_a_changed_context_file_is_stale_and_a_disjoint_one_stands(self):
        self.record(files=["a.py", "b.py", "ctx.py"])
        self.advance(**{"elsewhere.py": "e\n"})
        git(self.root, "rebase", "-q", "main")
        result = gate.check_review(self.root, "demo", base="main")
        self.assertTrue(result["ok"], result["reason"])
        self.assertTrue(result["base_moved"])
        self.advance(**{"ctx.py": "# moved again\n"})
        git(self.root, "rebase", "-q", "main")
        result = gate.check_review(self.root, "demo", base="main")
        self.assertFalse(result["ok"])
        self.assertIn("ctx.py", result["changed"])


class TestPathsRuleIsTheDriversRule(unittest.TestCase):
    def test_the_core_reads_a_paths_field_like_ship_state(self):
        import ship_state
        for value in ("`src/a/**`, tests/a/**", "src/{a,b}/**  lib/x.py", "none", "", None, "-, n/a",
                      ["x/**", "x/**", "`y`"]):
            self.assertEqual(gate._parse_paths(value), ship_state.parse_paths(value), value)


class TestCurrentBaseIsPassedByCallers(Repo):
    """I2: a branch rebased onto a moved base is judged against that base when the caller knows it."""

    def advance(self, **files):
        git(self.root, "checkout", "-q", "main")
        for name, text in files.items():
            write(self.root, name, text)
        commit(self.root, "main moves")
        git(self.root, "checkout", "-q", "feature")
        git(self.root, "rebase", "-q", "main")

    def test_a_disjoint_move_keeps_the_review_when_the_caller_passes_the_current_base(self):
        self.record(files=["a.py", "b.py", "ctx.py"])
        self.advance(**{"elsewhere.py": "e\n"})
        self.assertTrue(gate.check_review(self.root, "demo", base="main")["ok"])
        # without it everything that came in with the rebase reads as changed: closed, not open
        stale = gate.check_review(self.root, "demo")
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["uncovered"], ["elsewhere.py"])

    def test_an_intersecting_move_is_stale_even_with_the_current_base(self):
        self.record(files=["a.py", "b.py", "ctx.py"])
        self.advance(**{"ctx.py": "# moved on main\n"})
        result = gate.check_review(self.root, "demo", base="main")
        self.assertFalse(result["ok"])
        self.assertTrue(result["stale"])

    def test_gate_require_review_uses_its_own_base(self):
        from test_gate_cli import PASSING, _Project
        with _Project(PASSING) as root:
            root = os.path.realpath(root)
            git(root, "init", "-q", "-b", "main")
            git(root, "add", "-A")
            git(root, "commit", "-q", "-m", "base")
            git(root, "checkout", "-q", "-b", "feature")
            write(root, "feature.py", "f\n")
            commit(root, "feature")
            gate.record_review(root, "demo", "APPROVED", ["feature.py", "flow.config.json"], [], "rev", base="main")
            git(root, "checkout", "-q", "main")
            write(root, "elsewhere.py", "e\n")
            commit(root, "main moves")
            git(root, "checkout", "-q", "feature")
            git(root, "rebase", "-q", "main")
            run = lambda *extra: subprocess.run(  # noqa: E731
                [sys.executable, REIN, "gate", root, "--only=test", "--require-review", "--change", "demo", *extra],
                capture_output=True, text=True, env=GIT_ENV)
            self.assertEqual(run("--base", "main").returncode, 0)
            self.assertEqual(run().returncode, 1)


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


class TestLegacyEpisode(Repo):
    def test_a_legacy_episode_keeps_todays_answer_and_says_unverified(self):
        make_legacy(gate.record_review(self.root, "demo", "APPROVED", ["a.py", "b.py"], [], "rev"))
        result = gate.check_review(self.root, "demo")
        self.assertTrue(result["ok"])
        self.assertEqual((result["coverage"], result["state"]), ("unverified", "unverified"))

    def test_I1_an_approval_this_rein_recorded_without_a_base_never_approves(self):
        gate.record_review(self.root, "demo", "APPROVED", ["a.py"], [], "rev")  # b.py changed, unlisted
        result = gate.check_review(self.root, "demo")
        self.assertFalse(result["ok"])
        self.assertEqual((result["state"], result["coverage"]), ("no_base", "unverified"))
        self.assertIn("recorded without --base: re-record with --base <ref>", result["reason"])

    def test_I1_the_same_holds_when_every_file_was_listed(self):
        gate.record_review(self.root, "demo", "APPROVED", ["a.py", "b.py"], [], "rev")
        self.assertFalse(gate.check_review(self.root, "demo")["ok"])
        self.assertFalse(gate.check_review(self.root, "demo", base="main")["ok"])

    def test_missing_review_state(self):
        self.assertEqual(gate.check_review(self.root, "demo")["state"], "missing")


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

    def test_check_of_a_legacy_episode_prints_unverified(self):
        make_legacy(gate.record_review(self.root, "demo", "APPROVED", ["a.py"], [], "rev"))
        out = self.run_cli("check")
        self.assertEqual(out.returncode, 0)
        self.assertIn("coverage: unverified", out.stdout)

    def test_I1_recording_without_a_base_is_accepted_but_warns_and_does_not_approve(self):
        done = self.run_cli("record", "--verdict", "APPROVED", "--reviewer", "rev", "--files", "a.py")
        self.assertEqual(done.returncode, 0, done.stdout)  # the contract: recording stays accepted
        self.assertIn("will not approve", done.stderr)
        self.assertIn("--base", done.stderr)
        out = self.run_cli("check")
        self.assertEqual(out.returncode, 1)
        self.assertIn("recorded without --base: re-record with --base <ref>", out.stdout)

    def test_recording_with_a_base_does_not_warn(self):
        done = self.run_cli("record", "--verdict", "APPROVED", "--reviewer", "rev", "--files", "a.py,b.py",
                            "--base", "main")
        self.assertEqual(done.stderr, "")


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
        for needle in ("--base", "context files", "deleted", "unverified"):
            self.assertIn(needle, text)


# What the integration queue of PROXIMA Engineering requires of an episode, re-implemented minimally
# so the test imports nothing from PROXIMA. Source (read-only, never edited):
#   products/proxima/proxima-engineering/scripts/integration-candidate.py
#   review_record lines 91-125 (schema, verdict, reviewer_actor, reviewed_files, reviewed_state_hash,
#   no BLOCKING finding, 64-hex digests) and source_review lines 127-157 (the committed bytes of each
#   reviewed file match the digest; every file changed since the single merge base is reviewed).
class QueueReader:
    def __init__(self, root):
        self.root = root

    def git(self, *args):
        return subprocess.run(["git", "-C", self.root, *args], capture_output=True, env=GIT_ENV, check=True).stdout

    def review_record(self, episode):
        if (episode.get("schema") != 1 or episode.get("verdict") != "APPROVED"
                or not episode.get("reviewer_actor") or episode["reviewer_actor"] == "implementer"
                or not episode.get("reviewed_files")
                or gate.state_hash(episode["reviewed_files"]) != episode.get("reviewed_state_hash")
                or any(f.get("severity") == "BLOCKING" for f in episode.get("findings", []))):
            raise ValueError("no compatible approved review")
        for digest in episode["reviewed_files"].values():
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError("invalid review digest")
        return episode["reviewed_files"], episode["reviewed_state_hash"]

    def source_review(self, base, episode):
        files, _state = self.review_record(episode)
        head = self.git("rev-parse", "HEAD").decode().strip()
        ancestors = self.git("merge-base", "--all", base, head).decode().split()
        if len(ancestors) != 1:
            raise ValueError("ambiguous reviewed baseline")
        paths = {p.decode() for p in self.git("diff", "--name-only", "-z", "--no-renames",
                                              ancestors[0], head).split(b"\0") if p}
        for path, digest in files.items():
            entry = self.git("ls-tree", head, "--", ":(literal)" + path).decode()
            if not entry.startswith(("100644 blob ", "100755 blob ")):
                raise ValueError("unsupported reviewed file mode for %s" % path)
            if hashlib.sha256(self.git("cat-file", "blob", "%s:%s" % (head, path))).hexdigest() != digest:
                raise ValueError("committed bytes differ from review for %s" % path)
        missing = paths - files.keys()
        if missing:
            raise ValueError("missing review coverage for %s" % ", ".join(sorted(missing)))
        return paths


class TestTheQueueStillReadsNewEpisodes(Repo):
    def episode(self, ep):
        with open(ep["path"], encoding="utf-8") as fh:
            return json.load(fh)

    def test_a_new_format_episode_passes_the_queues_checks_unchanged(self):
        ep = self.record(files=["a.py", "b.py", "ctx.py"])  # context file included
        self.assertEqual(QueueReader(self.root).source_review("main", self.episode(ep)), {"a.py", "b.py"})

    def test_a_change_with_a_deletion_is_rejected_by_the_queue_exactly_as_before(self):
        git(self.root, "rm", "-q", "gone.py")
        commit(self.root, "delete")
        ep = self.record(files=["a.py", "b.py", "gone.py"])  # REIN covers it; the queue cannot read it yet
        with self.assertRaises(ValueError) as caught:
            QueueReader(self.root).source_review("main", self.episode(ep))
        self.assertIn("missing review coverage for gone.py", str(caught.exception))
        legacy = gate.record_review(self.root, "demo", "APPROVED", ["a.py", "b.py"], [], "rev")
        with self.assertRaises(ValueError) as before:
            QueueReader(self.root).source_review("main", self.episode(legacy))
        self.assertEqual(str(before.exception), str(caught.exception))


if __name__ == "__main__":
    unittest.main()
