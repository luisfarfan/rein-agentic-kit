"""Run-scoped evidence: a pass is reused inside one ship run, in a repo whose global cache is off.

A repo with `gate.execution` has no persistent gate cache (its key cannot attest ignored inputs,
wrapped toolchains or services over days). Inside ONE `rein ship` run the same tree is gated by the
driver and then by the auditor: that pass is reused from a directory of the run, under the same key,
for a few hours at most.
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
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "plugins", "rein", "lib"))
REIN = os.path.join(REPO, "plugins", "rein", "bin", "rein")

import gate_cache  # noqa: E402
import gate_run  # noqa: E402
import ship  # noqa: E402
import verify  # noqa: E402


def _git(root, *args):
    subprocess.run(["git", "-C", root, "-c", "user.name=t", "-c", "user.email=t@t",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True)


class EvidenceCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "proj")
        self.cache = os.path.join(self.tmp, "cache")
        self.evidence = os.path.join(self.tmp, "run.evidence")
        os.makedirs(os.path.join(self.root, "src"))
        with open(os.path.join(self.root, "src", "a.py"), "w", encoding="utf-8") as fh:
            fh.write("a = 1\n")
        subprocess.run(["git", "init", "-q", self.root], check=True)
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "base")
        patcher = mock.patch.dict(os.environ, {"REIN_CACHE_DIR": self.cache})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.calls = []

    def resolved(self, **execution):
        execution = {"runner": [sys.executable, "-c", "pass"], "slots": {"test": "heavy"}, **execution}
        return {"commands": {"lint": "true", "test": "true"}, "gate": {"execution": execution}}

    def fake_run(self, outcome="ok", governed_report=False):
        def run(slot, command, root, timeout, **kw):
            self.calls.append(slot)
            report = {"executionState": "passed"} if governed_report and outcome == "ok" else None
            return verify.CommandResult(slot, command, True, outcome, 0 if outcome == "ok" else 1, [], 1,
                                        execution=report)
        return run

    def steps(self, *slots):
        return [(s, "true", "true") for s in slots or ("lint",)]

    def go(self, resolved, *slots, evidence=None, cache=True, run=None, **kw):
        return gate_run.run_steps(self.root, self.steps(*slots), lambda s, c: 5, cache=cache,
                                  run=run or self.fake_run(), resolved=resolved,
                                  run_evidence=self.evidence if evidence is None else evidence, **kw)

    def global_files(self):
        found = []
        for base, _dirs, files in os.walk(os.path.join(self.cache, "gate")):  # not the durations history
            found += files
        return found

    def stored(self):
        found = []
        for base, _dirs, files in os.walk(self.evidence):
            found += [os.path.join(base, f) for f in files if f.endswith(".json") and not f.startswith(".tmp")]
        return found


class TestRunEvidence(EvidenceCase):
    def test_a_second_identical_call_is_served_from_the_runs_evidence(self):
        resolved = self.resolved()
        first = self.go(resolved)
        second = self.go(resolved)
        self.assertEqual(self.calls, ["lint"], "the second call must not run the slot")
        self.assertNotIn("runEvidence", first["results"]["lint"])
        self.assertTrue(second["results"]["lint"]["cached"])
        self.assertTrue(second["results"]["lint"]["runEvidence"])
        self.assertEqual(len(self.stored()), 1)

    def test_the_global_cache_is_neither_read_nor_written(self):
        resolved = self.resolved()
        self.go(resolved)
        self.go(resolved)
        self.assertEqual(self.global_files(), [])
        self.assertEqual(len(self.stored()), 1)

    def test_an_edit_to_a_tracked_file_runs_again(self):
        resolved = self.resolved()
        self.go(resolved)
        with open(os.path.join(self.root, "src", "a.py"), "w", encoding="utf-8") as fh:
            fh.write("a = 2\n")
        self.go(resolved)
        self.assertEqual(self.calls, ["lint", "lint"])

    def test_a_new_untracked_file_runs_again(self):
        resolved = self.resolved()
        self.go(resolved)
        with open(os.path.join(self.root, "src", "b.py"), "w", encoding="utf-8") as fh:
            fh.write("b = 1\n")
        self.go(resolved)
        self.assertEqual(self.calls, ["lint", "lint"])

    def test_an_explicit_opt_out_runs_every_time(self):
        resolved = self.resolved(runEvidence=False)
        self.go(resolved)
        report = self.go(resolved)
        self.assertEqual(self.calls, ["lint", "lint"])
        self.assertFalse(report["results"]["lint"].get("cached"))
        self.assertEqual(self.stored(), [])

    def test_any_other_runEvidence_value_is_enabled(self):
        resolved = self.resolved(runEvidence="no")
        self.go(resolved)
        self.go(resolved)
        self.assertEqual(self.calls, ["lint"])

    def test_no_cache_disables_run_evidence_too(self):
        resolved = self.resolved()
        self.go(resolved, cache=False)
        self.go(resolved, cache=False)
        self.assertEqual(self.calls, ["lint", "lint"])
        self.assertEqual(self.stored(), [])

    def test_a_failure_is_never_stored(self):
        resolved = self.resolved()
        report = self.go(resolved, run=self.fake_run("failed"))
        self.assertEqual(report["results"]["lint"]["outcome"], "failed")
        self.assertEqual(self.stored(), [])
        self.go(resolved)
        self.assertEqual(self.calls, ["lint", "lint"])

    def test_an_entry_older_than_the_limit_is_ignored(self):
        resolved = self.resolved()
        self.go(resolved)
        (path,) = self.stored()
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        data["storedAt"] = time.time() - gate_cache.RUN_EVIDENCE_MAX_AGE - 60
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        self.go(resolved)
        self.assertEqual(self.calls, ["lint", "lint"])

    def test_the_global_cache_ages_are_unchanged(self):
        gate_cache.put(self.root, "k", {"outcome": "ok"})
        path = gate_cache._path(self.root, "k")
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        data["storedAt"] = time.time() - gate_cache.RUN_EVIDENCE_MAX_AGE - 60
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        self.assertIsNotNone(gate_cache.get(self.root, "k"))
        self.assertIsNone(gate_cache.get(self.root, "k", max_age=gate_cache.RUN_EVIDENCE_MAX_AGE))

    def test_a_governed_pass_without_the_engines_report_is_not_stored(self):
        resolved = self.resolved()
        report = self.go(resolved, "test")
        self.assertEqual(self.stored(), [])
        self.assertIn("cacheRefused", report["results"]["test"])

    def test_a_governed_pass_with_the_engines_report_is_reused(self):
        resolved = self.resolved()
        run = self.fake_run(governed_report=True)
        self.go(resolved, "test", run=run)
        report = self.go(resolved, "test", run=run)
        self.assertEqual(self.calls, ["test"])
        self.assertTrue(report["results"]["test"]["runEvidence"])

    def test_a_declared_input_changes_the_key(self):
        resolved = self.resolved()
        resolved["gate"]["cacheInputs"] = {"files": ["env.test"]}
        env_file = os.path.join(self.root, "env.test")
        with open(env_file, "w", encoding="utf-8") as fh:
            fh.write("A=1\n")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "env")
        self.go(resolved)
        with open(env_file, "w", encoding="utf-8") as fh:
            fh.write("A=2\n")
        _git(self.root, "commit", "-q", "-am", "env2")
        self.go(resolved)
        self.assertEqual(self.calls, ["lint", "lint"])

    def test_an_unreadable_declared_input_is_never_answered_from_evidence(self):
        resolved = self.resolved()
        resolved["gate"]["cacheInputs"] = {"versions": ["exit 3"]}
        self.go(resolved)
        self.go(resolved)
        self.assertEqual(self.calls, ["lint", "lint"])
        self.assertEqual(self.stored(), [])

    def test_without_run_evidence_a_governed_repo_is_not_cached(self):
        resolved = self.resolved()
        self.go(resolved, evidence="")
        self.go(resolved, evidence="")
        self.assertEqual(self.calls, ["lint", "lint"])
        self.assertEqual(self.global_files(), [])

    def test_a_repo_with_its_cache_on_keeps_the_global_cache(self):
        resolved = self.resolved(cache=True)
        self.go(resolved)
        report = self.go(resolved)
        self.assertEqual(self.calls, ["lint"])
        self.assertTrue(report["results"]["lint"]["cached"])
        self.assertNotIn("runEvidence", report["results"]["lint"])
        self.assertEqual(self.stored(), [])
        self.assertTrue(self.global_files())

    def test_prepare_stays_all_or_nothing(self):
        resolved = self.resolved()
        resolved["commands"]["lint"] = resolved["commands"]["test"] = "true"
        self.go(resolved, "lint", prepare="true")
        report = self.go(resolved, "lint", prepare="true")
        self.assertEqual(self.calls, ["prepare", "lint"])
        self.assertTrue(report["results"]["lint"]["runEvidence"])
        self.assertNotIn("prepare", report["results"], "everything was answered for this tree")


class TestRunEvidenceCli(EvidenceCase):
    def test_rein_gate_run_evidence_reuses_a_pass_and_leaves_the_global_cache_empty(self):
        log = os.path.join(self.tmp, "runs.log")
        cfg = {"stack": "python", "commands": {"lint": "echo lint >> %s" % log},
               "gate": {"execution": {"runner": [sys.executable, "-c", "pass"], "slots": {"test": "heavy"}}}}
        with open(os.path.join(self.root, "flow.config.json"), "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "cfg")

        def gate(*extra):
            res = subprocess.run([sys.executable, REIN, "gate", self.root, "--json", "--only", "lint", *extra],
                                 capture_output=True, text=True, env=dict(os.environ))
            return res.returncode, json.loads(res.stdout)

        self.assertEqual(gate("--run-evidence", self.evidence)[0], 0)
        code, payload = gate("--run-evidence", self.evidence)
        self.assertEqual(code, 0, payload)
        self.assertTrue(payload["report"]["results"]["lint"]["runEvidence"])
        with open(log, encoding="utf-8") as fh:
            self.assertEqual(fh.read().split(), ["lint"])
        self.assertEqual(self.global_files(), [])
        code, payload = gate("--run-evidence", self.evidence, "--no-cache")
        self.assertFalse(payload["report"]["results"]["lint"].get("cached"))
        with open(log, encoding="utf-8") as fh:
            self.assertEqual(fh.read().split(), ["lint", "lint"])


class TestShipSide(unittest.TestCase):
    def test_audit_gate_command_carries_the_runs_evidence(self):
        full = ship.audit_gate_command("/wt", "api", "/plan", run_evidence="/s/c.evidence")
        self.assertTrue(full.endswith("--tier full --run-evidence /s/c.evidence"), full)
        scoped = ship.audit_gate_command("/wt", "api", "/plan", task_base="abc", run_evidence="/s/c.evidence")
        self.assertIn("--tier task --base abc --defer-full-test --run-evidence /s/c.evidence", scoped)
        self.assertNotIn("--run-evidence", ship.audit_gate_command("/wt", "api", "/plan"))

    def test_default_gate_runner_passes_it_to_rein_gate(self):
        seen = {}

        def fake_run(argv, **kw):
            seen["argv"] = argv
            return subprocess.CompletedProcess(argv, 0, "{}", "")
        with mock.patch.object(ship.subprocess, "run", fake_run):
            ship.default_gate_runner("/wt", True, 60, run_evidence="/s/c.evidence")
            self.assertEqual(seen["argv"][seen["argv"].index("--run-evidence") + 1], "/s/c.evidence")
            ship.default_gate_runner("/wt", True, 60)
            self.assertNotIn("--run-evidence", seen["argv"])

    def test_the_driver_names_an_evidence_dir_beside_its_state(self):
        drv = ship._Driver.__new__(ship._Driver)
        drv.spath, drv.dry_run = "/s/change.json", False
        self.assertEqual(drv.run_evidence_dir(), "/s/change.evidence")
        drv.state = ship.ss.ShipState(change="change", plan_path="", run_id="run_1")
        # One directory per run: a new run of the same change never reuses an earlier run's passes.
        self.assertEqual(drv.run_evidence_dir(), "/s/change.evidence/run_1")
        drv.dry_run = True
        self.assertEqual(drv.run_evidence_dir(), "")


if __name__ == "__main__":
    unittest.main()
