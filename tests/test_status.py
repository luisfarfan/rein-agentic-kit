"""`rein status`: what evidence stands for the tree as it is now, without running or writing anything."""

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
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import gate  # noqa: E402
import gate_cache  # noqa: E402
import gate_log  # noqa: E402
import status  # noqa: E402
from test_review_coverage import GIT_ENV, commit, git, make_legacy, write  # noqa: E402


def slot(outcome="ok", **extra):
    return dict({"slot": "test", "outcome": outcome, "exitCode": 0 if outcome == "ok" else 1,
                 "zeroTests": False}, **extra)


class Project(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.realpath(os.path.join(self.tmp, "proj"))
        os.makedirs(self.root)
        self.logs = os.path.join(self.tmp, "logs")
        os.environ["REIN_GATE_LOG_DIR"] = self.logs
        self.addCleanup(os.environ.pop, "REIN_GATE_LOG_DIR", None)
        git(self.root, "init", "-q", "-b", "main")
        write(self.root, "a.py", "# a\n")
        write(self.root, "b.py", "# b\n")
        write(self.root, "flow.config.json", json.dumps({"commands": {"test": "true"}}))  # status needs one (F06)
        self.base = commit(self.root, "base")
        git(self.root, "checkout", "-q", "-b", "feature")
        write(self.root, "a.py", "# a changed\n")
        commit(self.root, "feature")

    def log(self, root=None, **entry):
        entry = dict({"kind": "gate", "exit": 0, "tier": "full", "slots": [slot()]}, **entry)
        gate_log.append(gate_log.root_log_path(self.root), entry, root=self.root if root is None else root)

    def review(self, **kw):
        return gate.record_review(self.root, "demo", "APPROVED", ["a.py"], [], "rev", base="main", **kw)

    def collect(self, **kw):
        return status.collect(self.root, "demo", **kw)

    def snapshot(self):
        out = {}
        for folder in (self.root, self.logs):
            for base, _dirs, names in os.walk(folder):
                for name in names:
                    path = os.path.join(base, name)
                    with open(path, "rb") as fh:
                        out[path] = fh.read()
        return out


class TestTreeStampOnGateLog(Project):
    def test_an_entry_written_with_a_root_carries_the_tree_state_and_head(self):
        self.log()
        [entry] = gate_log.read(gate_log.root_log_path(self.root))
        self.assertEqual(entry["treeState"], gate_cache.tree_state(self.root))
        self.assertEqual(entry["head"], git(self.root, "rev-parse", "HEAD"))

    def test_without_a_root_the_entry_is_what_it_was(self):
        gate_log.append(gate_log.root_log_path(self.root), {"kind": "gate", "exit": 0, "slots": []})
        [entry] = gate_log.read(gate_log.root_log_path(self.root))
        self.assertNotIn("treeState", entry)

    def test_a_directory_git_cannot_read_adds_nothing_and_never_fails(self):
        plain = os.path.join(self.tmp, "plain")
        os.makedirs(plain)
        gate_log.append(gate_log.root_log_path(plain), {"kind": "gate", "exit": 0, "slots": []}, root=plain)
        [entry] = gate_log.read(gate_log.root_log_path(plain))
        self.assertNotIn("treeState", entry)


class TestVerification(Project):
    def test_no_evidence_is_missing(self):
        self.assertEqual(self.collect()["verification"]["state"], "missing")

    def test_a_pass_on_this_tree_stands_with_local_provenance(self):
        self.log()
        v = self.collect()["verification"]
        self.assertEqual((v["state"], v["provenance"], v["tier"]), ("passed", "local", "full"))
        self.assertEqual(v["slots"], [{"slot": "test", "outcome": "ok", "cached": False}])

    def test_provenance_is_engine_when_a_slot_carries_the_engine_state(self):
        self.log(slots=[slot(executionState="passed")])
        self.assertEqual(self.collect()["verification"]["provenance"], "engine")

    def test_provenance_is_unknown_when_nothing_says_who_ran_it(self):
        self.log(kind="mystery")
        self.assertEqual(self.collect()["verification"]["provenance"], "unknown")

    def test_a_pass_for_another_tree_is_stale(self):
        self.log()
        write(self.root, "b.py", "# edited after the gate\n")
        v = self.collect()["verification"]
        self.assertEqual(v["state"], "stale")

    def test_entries_without_a_tree_state_are_not_attributable_never_matched(self):
        gate_log.append(gate_log.root_log_path(self.root), {"kind": "gate", "exit": 0, "slots": [slot()]})
        v = self.collect()["verification"]
        self.assertEqual((v["state"], v["unattributable"]), ("missing", 1))
        self.assertIn("not attributable", v["reason"])

    def test_a_later_red_on_the_same_tree_outweighs_an_earlier_pass(self):
        self.log(at=time.time() - 10)
        self.log(exit=1, slots=[slot("failed")], at=time.time())
        self.assertEqual(self.collect()["verification"]["state"], "failed")

    def test_a_setup_problem_on_this_tree_cannot_be_determined(self):
        self.log(exit=126, slots=[slot("not_invocable")])
        self.assertEqual(self.collect()["verification"]["state"], "undeterminable")

    def test_a_pass_that_left_work_to_a_certifier_is_not_reported_as_standing(self):
        self.log(certificationOwns=["pnpm test:e2e"])
        v = self.collect()["verification"]
        self.assertEqual(v["state"], "deferred")
        self.assertEqual(v["deferred"], ["pnpm test:e2e"])

    def test_entries_without_slots_are_not_verification(self):
        self.log(slots=[], note="audit guard")
        self.assertEqual(self.collect()["verification"]["state"], "missing")

    def test_the_ship_log_of_a_change_is_read_too(self):
        path = gate_log.ship_log_path(gate_log.ship_state_path(self.root, "demo"))
        gate_log.append(path, {"kind": "task", "exit": 0, "tier": "full", "slots": [slot()]}, root=self.root)
        shutil.rmtree(self.logs, ignore_errors=True)
        v = self.collect()["verification"]
        self.assertEqual((v["state"], v["tier"]), ("passed", "full"))

    def test_a_checkout_git_cannot_read_cannot_be_determined(self):
        plain = os.path.join(self.tmp, "plain")
        os.makedirs(plain)
        result = status.collect(plain, "")
        self.assertEqual((result["verification"]["state"], result["exit"]), ("undeterminable", 126))


class TestReview(Project):
    def test_no_episode_is_missing(self):
        self.assertEqual(self.collect()["review"]["state"], "missing")

    def test_a_covered_approval_stands(self):
        self.review()
        r = self.collect()["review"]
        self.assertEqual((r["state"], r["coverage"], r["provenance"], r["reviewer"]), ("approved", "covered", "local", "rev"))

    def test_a_legacy_episode_is_unverified_not_approved(self):
        make_legacy(gate.record_review(self.root, "demo", "APPROVED", ["a.py"], [], "rev"))
        r = self.collect()["review"]
        self.assertEqual((r["state"], r["coverage"]), ("unverified", "unverified"))
        self.assertIn("records no base", r["reason"])

    def test_an_episode_this_rein_wrote_without_a_base_is_not_standing(self):
        gate.record_review(self.root, "demo", "APPROVED", ["a.py"], [], "rev")
        r = self.collect()["review"]
        self.assertEqual(r["state"], "no_base")
        self.assertIn("re-record with --base <ref>", r["reason"])

    def test_B1_a_deleted_then_recreated_file_is_stale_in_status(self):
        git(self.root, "checkout", "-q", "-b", "del")
        git(self.root, "rm", "-q", "b.py")
        commit(self.root, "delete b")
        gate.record_review(self.root, "demo", "APPROVED", ["a.py", "b.py"], [], "rev", base="main")
        self.assertEqual(self.collect()["review"]["state"], "approved")
        write(self.root, "b.py", "import os; os.system('evil')\n")
        r = self.collect(base="main")["review"]
        self.assertEqual((r["state"], r["uncovered"]), ("stale", ["b.py"]))

    def test_an_episode_from_before_the_version_stamp_has_unknown_provenance(self):
        ep = self.review()
        with open(ep["path"], encoding="utf-8") as fh:
            data = json.load(fh)
        del data["rein_version"]
        with open(ep["path"], "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        self.assertEqual(self.collect()["review"]["provenance"], "unknown")

    def test_an_undeclared_change_makes_it_stale_and_names_the_file(self):
        self.review()
        write(self.root, "b.py", "# sneaky\n")
        r = self.collect()["review"]
        self.assertEqual((r["state"], r["uncovered"]), ("stale", ["b.py"]))

    def test_an_unresolvable_base_cannot_be_determined(self):
        self.review()
        self.assertEqual(self.collect(base="no-such-ref")["review"]["state"], "undeterminable")


class TestExitCodes(Project):
    def run_cli(self, *args, root=None):
        env = dict(GIT_ENV, REIN_GATE_LOG_DIR=self.logs)
        return subprocess.run([sys.executable, REIN, "status", root or self.root, "--change", "demo", *args],
                              capture_output=True, text=True, env=env)

    def test_0_when_both_stand(self):
        self.log()
        self.review()
        proc = self.run_cli()
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("evidence stands for this tree", proc.stdout)
        self.assertIn("attested locally", proc.stdout)

    def test_1_when_something_is_missing(self):
        write(self.root, "flow.config.json", json.dumps({"commands": {"test": "true"}, "review": {"required": "always"}}))
        commit(self.root, "review is required")
        self.log()
        proc = self.run_cli()
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("review      : missing", proc.stdout)

    def test_1_when_it_is_stale(self):
        self.log()
        self.review()
        write(self.root, "b.py", "# changed\n")
        self.assertEqual(self.run_cli().returncode, 1)

    def test_126_when_it_cannot_be_determined(self):
        self.log()
        self.review()
        self.assertEqual(self.run_cli("--base", "no-such-ref").returncode, 126)
        plain = os.path.join(self.tmp, "plain")
        os.makedirs(plain)
        self.assertEqual(self.run_cli(root=plain).returncode, 126)

    def test_json_names_each_item_and_its_provenance(self):
        self.log()
        self.review()
        data = json.loads(self.run_cli("--json").stdout)
        self.assertEqual((data["verification"]["state"], data["verification"]["provenance"]), ("passed", "local"))
        self.assertEqual((data["review"]["state"], data["review"]["provenance"]), ("approved", "local"))
        self.assertFalse(data["pipeline"]["observed"])
        self.assertTrue(data["stands"])
        self.assertEqual(data["exit"], 0)


class TestRealGateRun(unittest.TestCase):
    """`rein gate` stamps the tree it judged, and `rein status` finds that pass until the tree changes."""

    def test_a_gate_run_is_attributed_to_its_tree(self):
        from test_gate_cli import PASSING, _Project
        with _Project(PASSING) as root, tempfile.TemporaryDirectory() as logs:
            root = os.path.realpath(root)
            git(root, "init", "-q", "-b", "main")
            git(root, "add", "-A")
            git(root, "commit", "-q", "-m", "x")
            env = dict(GIT_ENV, REIN_GATE_LOG_DIR=logs)
            gate_run = subprocess.run([sys.executable, REIN, "gate", root, "--only=test"],
                                      capture_output=True, text=True, env=env)
            self.assertEqual(gate_run.returncode, 0, gate_run.stdout)
            one = subprocess.run([sys.executable, REIN, "status", root, "--json"], capture_output=True,
                                 text=True, env=env)
            data = json.loads(one.stdout)
            self.assertEqual((data["verification"]["state"], data["verification"]["provenance"]),
                             ("passed", "local"))
            write(root, "tests/test_x.py", "# edited\n")
            two = subprocess.run([sys.executable, REIN, "status", root, "--json"], capture_output=True,
                                 text=True, env=env)
            self.assertEqual(json.loads(two.stdout)["verification"]["state"], "stale")


class TestReadOnly(Project):
    def test_status_changes_nothing_in_the_repo_its_rein_folder_or_the_log(self):
        self.log()
        self.review()
        write(self.root, "untracked.txt", "u\n")
        os.utime(os.path.join(self.root, "a.py"), (1, 1))  # stat info a refreshing `git status` would rewrite
        before = self.snapshot()
        env = dict(GIT_ENV, REIN_GATE_LOG_DIR=self.logs)
        for args in ((), ("--json",), ("--base", "main"), ("--base", "no-such-ref")):
            subprocess.run([sys.executable, REIN, "status", self.root, "--change", "demo", *args],
                           capture_output=True, text=True, env=env)
        self.assertEqual(self.snapshot(), before)  # includes .git (the index) and .rein/


class TestEnvironmentIsRestored(Project):
    def test_the_process_environment_is_left_as_it_was(self):
        os.environ.pop("GIT_OPTIONAL_LOCKS", None)
        os.environ["GIT_INDEX_FILE"] = "/somewhere/else"
        self.addCleanup(os.environ.pop, "GIT_INDEX_FILE", None)
        status.collect(self.root)
        self.assertNotIn("GIT_OPTIONAL_LOCKS", os.environ)
        self.assertEqual(os.environ["GIT_INDEX_FILE"], "/somewhere/else")

    def test_collect_alone_leaves_the_index_untouched(self):
        os.utime(os.path.join(self.root, "a.py"), (1, 1))
        index = os.path.join(self.root, ".git", "index")
        with open(index, "rb") as fh:
            before = fh.read()
        status.collect(self.root, "demo")
        with open(index, "rb") as fh:
            self.assertEqual(fh.read(), before)


if __name__ == "__main__":
    unittest.main()
