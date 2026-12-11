"""3.3 Minimum Effective Structure: certify once.

REIN's own gate passed on a tree just before the audit; the auditor's gate command would run the same
checks on the same tree. The brief says the evidence stands -- only while the checkout is still exactly
that tree -- and otherwise asks for the run, as before. Also: the real time limit the driver applies is
said to the agent it limits.
"""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home and gate log)
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "plugins", "rein", "lib"))

import gate_cache  # noqa: E402
import ship  # noqa: E402
import ship_state as ss  # noqa: E402


def _git(path, *args):
    subprocess.run(["git", "-C", path, *args], check=True, capture_output=True, text=True)


class _Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.realpath(self.tmp.name)
        _git(self.path, "init", "-q", "-b", "main")
        _git(self.path, "config", "user.email", "t@example.com")
        _git(self.path, "config", "user.name", "t")
        with open(os.path.join(self.path, "a.py"), "w") as fh:
            fh.write("x = 1\n")
        _git(self.path, "add", ".")
        _git(self.path, "commit", "-qm", "init")

    def tearDown(self):
        self.tmp.cleanup()

    def spec(self, gated):
        return ship.build_audit_spec({}, {self.path: ["a.py"]}, "R", self.path, "demo",
                                     gate_commands={self.path: "rein gate %s" % self.path}, gated_trees=gated)


class GateEvidenceStands(_Repo):
    def test_same_tree_says_the_evidence_stands_and_does_not_ask_for_the_run(self):
        tree = gate_cache.snapshot(self.path)["state"]
        spec = self.spec({self.path: tree})
        self.assertIn("REIN's gate passed on this exact tree just before this audit", spec)
        self.assertIn("do not run it again", spec)
        self.assertNotIn("Mechanical checks: run `", spec)
        # The command is still named, for a tree that moved under the auditor.
        self.assertIn("rein gate %s" % self.path, spec)

    def test_a_tree_changed_since_the_gate_asks_for_the_run(self):
        tree = gate_cache.snapshot(self.path)["state"]
        with open(os.path.join(self.path, "a.py"), "w") as fh:
            fh.write("x = 2\n")
        spec = self.spec({self.path: tree})
        self.assertIn("Mechanical checks: run `rein gate %s`" % self.path, spec)
        self.assertNotIn("do not run it again", spec)

    def test_an_untracked_file_since_the_gate_asks_for_the_run(self):
        tree = gate_cache.snapshot(self.path)["state"]
        with open(os.path.join(self.path, "new.py"), "w") as fh:
            fh.write("y = 1\n")
        self.assertIn("Mechanical checks: run `", self.spec({self.path: tree}))

    def test_no_recorded_gate_asks_for_the_run(self):
        for gated in (None, {}, {self.path: ""}, {"/elsewhere": "abc"}):
            self.assertIn("Mechanical checks: run `", self.spec(gated))

    def test_a_tree_that_is_not_a_checkout_never_stands(self):
        self.assertFalse(ship.gate_stands(tempfile.gettempdir() + "/rein-no-such-dir", "abc"))
        self.assertFalse(ship.gate_stands(self.path, ""))


class RenderWaiver(_Repo):
    def test_a_project_that_demands_a_render_is_not_equivalent(self):
        self.assertTrue(ship.renders_nothing(self.path))
        with open(os.path.join(self.path, "flow.config.json"), "w") as fh:
            json.dump({"stack": "python", "commands": {"test": "true"}, "verify": {"mode": "rendered"}}, fh)
        self.assertFalse(ship.renders_nothing(self.path))


class RepoGateRecordsTheJudgedTree(_Repo):
    """The driver keeps the tree its green pre-audit gate judged, and forgets it when the gate is red."""

    def _driver(self, code):
        tree = gate_cache.snapshot(self.path)["state"]
        report = json.dumps({"decision": {"decision": "PASS" if code == 0 else "FAIL"},
                             "report": {"results": {}, "treeState": tree}})

        class Cfg:
            gate_timeout_seconds = 60

        drv = ship._Driver.__new__(ship._Driver)
        drv.state = ss.ShipState(change="demo", plan_path="")
        drv.state.worktree_paths = {"r": self.path}
        drv.cfg, drv.root, drv.change, drv.spath, drv.dry_run = Cfg(), self.path, "demo", "", True
        drv.gate_runner = lambda *a, **k: (code, report)
        drv.say = lambda *_: None
        drv.save = lambda: None
        drv.base_resolution = lambda repo: ("", "no integration base in this test")
        drv.worktree_env = lambda repo, path: {}
        return drv, tree

    def _action(self):
        class A:
            repo, recheck, deferred = "r", (), ()
        return A()

    def test_a_project_that_demands_a_render_records_nothing(self):
        with open(os.path.join(self.path, "flow.config.json"), "w") as fh:
            json.dump({"stack": "python", "commands": {"test": "true"}, "verify": {"mode": "rendered"}}, fh)
        _git(self.path, "add", ".")
        _git(self.path, "commit", "-qm", "rendered")
        drv, _ = self._driver(0)
        drv.repo_gate_job(self._action())()
        self.assertEqual(drv.gated_trees, {})

    def test_a_certifier_owned_scoped_gate_records_even_when_rendered(self):
        # The scoped gate and the auditor's audit_gate_command run the same task tier: render plays no part.
        with open(os.path.join(self.path, "flow.config.json"), "w") as fh:
            json.dump({"stack": "python", "commands": {"test": "true"}, "verify": {"mode": "rendered"}}, fh)
        _git(self.path, "add", ".")
        _git(self.path, "commit", "-qm", "rendered")
        drv, tree = self._driver(0)
        drv.state.integration_bases = {}
        drv.base_resolution = lambda repo: ("main", "")
        seen = {}

        def runner(*a, **k):
            seen.update(k)
            return 0, json.dumps({"report": {"results": {}, "treeState": tree}})
        drv.gate_runner = runner
        with mock.patch.object(ship._ready, "resolve", return_value=(("sh", "q.sh"), "")), \
                mock.patch.object(ship._ready, "base_commit", return_value="abc123"):
            drv.repo_gate_job(self._action())()
        self.assertEqual(seen.get("tier"), "task")
        self.assertEqual(drv.gated_trees, {self.path: tree})

    def test_a_recheck_clears_and_records_nothing(self):
        drv, tree = self._driver(0)
        drv.repo_gate_job(self._action())()
        self.assertEqual(drv.gated_trees, {self.path: tree})
        action = self._action()
        action.recheck = ("tests.test_x",)
        with mock.patch.object(ship, "recheck_alone", return_value=(0, "ok")):
            drv.repo_gate_job(action)()
        self.assertEqual(drv.gated_trees, {})

    def test_a_superseded_job_landing_late_records_nothing(self):
        drv, tree = self._driver(0)
        stale = drv.repo_gate_job(self._action())
        drv.gate_runner = lambda *a, **k: (1, json.dumps({"report": {"results": {}, "treeState": tree}}))
        fresh = drv.repo_gate_job(self._action())
        fresh()
        drv.gate_runner = lambda *a, **k: (0, json.dumps({"report": {"results": {}, "treeState": tree}}))
        stale()
        self.assertEqual(drv.gated_trees, {})

    def test_green_gate_records_the_tree_and_red_forgets_it(self):
        drv, tree = self._driver(0)
        drv.repo_gate_job(self._action())()
        self.assertEqual(drv.gated_trees, {self.path: tree})
        drv.gate_runner = lambda *a, **k: (1, json.dumps({"report": {"results": {}, "treeState": tree}}))
        drv.repo_gate_job(self._action())()
        self.assertEqual(drv.gated_trees, {})


class TimeLimitIsSaid(unittest.TestCase):
    def test_line_only_for_a_positive_limit(self):
        self.assertIn("after 45 minutes", ship.time_limit_line(45))
        for nothing in (0, -1, None, "45", True):
            self.assertEqual(ship.time_limit_line(nothing), "")

    def test_audit_spec_carries_it(self):
        spec = ship.build_audit_spec({}, {"/wt/a": ["x.py"]}, "R", "/wt/a", "demo", time_limit_minutes=30)
        self.assertIn("after 30 minutes", spec)
        self.assertNotIn("Time: after", ship.build_audit_spec({}, {"/wt/a": ["x.py"]}, "R", "/wt/a", "demo"))


if __name__ == "__main__":
    unittest.main()
