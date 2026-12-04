"""The ship benchmark scenarios (tests/bench/ship_sim.py) as regression checks.

Each scenario drives the real ship_decide.decide with a virtual clock, once as REIN behaved before
(one worktree per repo, every Verification per task, the auditor re-running the full gate) and once
with lanes, deferred candidate checks and run evidence. `python3 tests/bench/ship_sim.py` prints the
metrics; these tests hold the guarantees the numbers rely on.
"""

from __future__ import annotations

import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "bench"))

import ship_sim  # noqa: E402


class Scenarios(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = {}
        for name, (make, script) in ship_sim.scenarios().items():
            cls.results[name] = {mode: ship_sim.Sim(make(), mode, copy.deepcopy(script)).run()
                                 for mode in ("current", "proposed")}

    def test_every_run_ends_approved_with_every_task_done(self):
        for name, row in self.results.items():
            for mode, m in row.items():
                self.assertTrue(m["finished"], (name, mode))
                self.assertEqual(m["audit"], "approved", (name, mode))
                self.assertEqual(m["tasks_done"], m["tasks"], (name, mode))

    def test_no_task_ever_has_two_live_sessions(self):
        for name, row in self.results.items():
            for mode, m in row.items():
                self.assertEqual(m["duplicate_live_sessions"], 0, (name, mode))

    def test_proposed_is_never_slower_and_spends_no_extra_session_but_a_redo(self):
        for name, row in self.results.items():
            cur, pro = row["current"], row["proposed"]
            self.assertLessEqual(pro["wall_minutes"], cur["wall_minutes"], name)
            self.assertEqual(pro["sessions"], cur["sessions"] + pro["serial_redos"], name)

    def test_independent_work_runs_in_parallel_and_dependencies_do_not(self):
        self.assertEqual(self.results["sequential"]["proposed"]["max_parallel"], 1)
        self.assertGreater(self.results["independent_same_repo"]["proposed"]["max_parallel"], 1)
        self.assertLess(self.results["independent_same_repo"]["proposed"]["wall_minutes"],
                        self.results["independent_same_repo"]["current"]["wall_minutes"])

    def test_candidate_checks_run_once_per_repo_and_the_auditor_reuses_the_gate(self):
        cur, pro = (self.results["candidate_level_verifications"][m] for m in ("current", "proposed"))
        self.assertEqual(cur["full_suite_runs"], 3)
        self.assertEqual(pro["full_suite_runs"], 0)
        self.assertEqual(pro["repo_gate_runs_with_deferred"], 1)
        for row in self.results.values():
            self.assertEqual(row["proposed"]["audit_full_gates"], 0)

    def test_an_overlap_is_redone_once_alone(self):
        pro = self.results["integration_conflict"]["proposed"]
        self.assertEqual(pro["serial_redos"], 1)

    def test_a_restart_mid_run_loses_and_duplicates_nothing(self):
        for mode in ("current", "proposed"):
            m = self.results["orchestrator_restart"][mode]
            self.assertTrue(m["restarted"], mode)
            self.assertEqual(m["redispatches"], 0, mode)


if __name__ == "__main__":
    unittest.main()
