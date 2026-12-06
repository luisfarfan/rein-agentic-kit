"""The drivers' read-only view (e2e D03, D06-D08): `rein watch <change>` says where the change is and,
per repo, the worktree `rein status` judges; `rein done` says the same when it refuses; a dead driver is
named as such; a quick that is closed before it is done is `cancelled`, and a ship run has one stop."""

from __future__ import annotations

import _state  # noqa: F401  (isolates the drivers' state home)
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugins", "rein", "lib"))

import ship  # noqa: E402
import ship_done  # noqa: E402
import ship_state  # noqa: E402
from orca_client import OrcaClient  # noqa: E402
from test_ship_done import CHANGE, Env as DoneBase, FakeOrca as DoneOrca, commit_file  # noqa: E402
from test_ship_ux import FakeOrca, _gate  # noqa: E402
from test_ship_watch import WatchCase  # noqa: E402


class WatchShowsDeliveryAndWhereTheEvidenceIs(WatchCase):
    def run_state(self, phase, **fields):
        state = ship_state.ShipState(change="demo", plan_path="", run_id="run_1", phase=phase)
        state.tasks["T001"] = ship_state.TaskState(id="T001", repo="api", deps=[], human_review=False,
                                                   verification="", type="", status="done")
        state.tasks["T002"] = ship_state.TaskState(id="T002", repo="web", deps=[], human_review=False,
                                                   verification="", type="", status="running")
        state.worktree_paths = {"api": "/wt/api", "web": "/wt/web"}
        for key, value in fields.items():
            setattr(state, key, value)
        ship_state.save(state, ship_state.state_path(self.root, "demo"))

    def test_finished_names_each_repos_delivery_and_the_worktree_rein_status_judges(self):
        self.run_state("done", audit_result="approved", delivery="reviewed", delivery_repos={
            "api": {"state": "queued", "detail": "queued at base abc123"},
            "web": {"state": "reviewed", "detail": "approved; no integration handoff"}})
        code, out = self.watch(FakeOrca())
        self.assertEqual(code, 0, out)
        self.assertIn("FINISHED demo: audit approved; delivery reviewed (not integrated yet)", out)
        self.assertIn("api: delivery queued (not integrated yet): queued at base abc123", out)
        self.assertIn("evidence: rein status /wt/api --change demo", out)
        self.assertIn("evidence: rein status /wt/web --change demo", out)

    def test_once_with_nothing_pending_shows_the_run_and_still_exits_one(self):
        self.run_state("running", delivery="")
        code, out = self.watch(FakeOrca(), once=True)
        self.assertEqual(code, 1, out)
        self.assertIn("RUNNING demo: phase running", out)
        self.assertIn("T001 done", out)
        self.assertIn("T002 running", out)
        self.assertIn("evidence: rein status /wt/api --change demo", out)

    def test_a_question_nobody_will_apply_says_the_driver_is_not_running(self):
        self.write_state("demo", {"g1": "question"})
        fake = FakeOrca(gates=[_gate("g1")])
        code, out = self.watch(fake, alive=False)
        self.assertEqual(code, 0, out)
        self.assertIn("PENDING g1 (question)", out)
        self.assertIn("no `rein ship demo` driver is running", out)
        self.assertIn("ship demo --root", out)  # the command that resumes it
        code, out = self.watch(fake, alive=True)
        self.assertNotIn("driver is running", out)


class DetachWithATabAlreadyThere(WatchCase):
    def detach(self):
        live = {"title": "rein ship demo", "handle": "term_old", "connected": True,
                "worktreePath": os.path.abspath(self.root)}
        fake = FakeOrca(terminals=[live])
        code, out = self.capture(ship.detach_ship, self.root, "demo", self.client(fake))
        self.assertEqual(fake.commands("terminal", "create"), [])
        return code, out

    def test_with_no_driver_alive_it_gives_the_command_to_type_in_that_tab(self):
        code, out = self.detach()
        self.assertEqual(code, 1)
        self.assertIn("no driver is running", out)
        self.assertIn("%s ship demo --root %s" % (ship.REIN, os.path.abspath(self.root)), out)

    def test_with_the_driver_alive_it_names_its_pid(self):
        lock, why = ship_state.driver_lock(self.root, "demo")
        self.assertIsNotNone(lock, why)
        self.addCleanup(lock.close)
        code, out = self.detach()
        self.assertEqual(code, 1)
        self.assertIn("pid %d" % os.getpid(), out)
        self.assertIn("rein watch demo", out)


class DoneRefusalSaysWhereThingsAre(DoneBase):
    def test_a_refusal_names_the_delivery_and_the_worktree_to_run_rein_status_on(self):
        root, wt = self.plan_repo(), self.worktree()
        commit_file(wt, "x.txt", "x\n", "feat: not integrated yet")
        self.state(root, {"api": wt})
        path = ship_state.state_path(root, CHANGE)
        with open(path) as fh:
            data = json.load(fh)
        with open(path, "w") as fh:
            json.dump(dict(data, delivery="reviewed", delivery_repos={"api": {"state": "reviewed", "detail": "approved"}}), fh)
        code = ship_done.run_done(root, CHANGE, OrcaClient(executable="ORCA", runner=DoneOrca(
            repos=[{"displayName": "api", "worktreeBaseRef": "origin/develop"}])),
            driver_alive=lambda c: False, say=self.say, env={}, cwd=root)
        self.assertEqual(code, 1, self.text())
        self.assertIn("NOT ready to close", self.text())
        self.assertIn("api: delivery reviewed (not integrated yet)", self.text())
        self.assertIn("evidence: rein status %s --change %s" % (wt, CHANGE), self.text())


if __name__ == "__main__":
    unittest.main()
