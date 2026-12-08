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
from test_ship_done import CHANGE, Env as DoneBase, FakeOrca as DoneOrca, QuickCloseBase, commit_file  # noqa: E402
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


class AQuickClosedBeforeItIsDoneIsCancelled(QuickCloseBase):
    def closed_record(self, workspace):
        with open(os.path.join(os.path.dirname(_state.record(workspace)), "quick.closed.json")) as fh:
            return json.load(fh)

    def test_without_a_green_done_the_record_says_cancelled(self):
        wt = self.quick_wt()
        self.record(wt)
        code = self.close(wt)[0]
        self.assertEqual(code, 0, self.text())
        self.assertIn("cancelled", self.text())
        self.assertEqual(self.closed_record(wt)["state"], "cancelled")
        self.assertFalse(os.path.exists(_state.record(wt)))

    def test_after_a_green_done_it_says_closed(self):
        wt = self.quick_wt()
        self.record(wt)
        with open(_state.record(wt)) as fh:
            data = json.load(fh)
        with open(_state.record(wt), "w") as fh:
            json.dump(dict(data, done_at=5.0), fh)
        self.assertEqual(self.close(wt)[0], 0, self.text())
        self.assertEqual(self.closed_record(wt)["state"], "closed")
        self.assertNotIn("cancelled", self.text())


class StoppingAShipRun(DoneBase):
    def cancel(self, root, orca, env=None, cwd=None):
        return ship_done.run_cancel(root, CHANGE, OrcaClient(executable="ORCA", runner=orca), say=self.say,
                                    env=env or {}, cwd=cwd or root)

    def running(self, root, wt):
        self.state(root, {"api": wt}, phase="running", audit_result="")
        path = ship_state.state_path(root, CHANGE)
        with open(path) as fh:
            data = json.load(fh)
        data["tasks"] = {"T001": {"id": "T001", "repo": "api", "deps": [], "human_review": False,
                                  "verification": "", "type": "", "status": "running", "dispatch_id": "d_1"}}
        with open(path, "w") as fh:
            json.dump(data, fh)
        return path

    def test_cancel_stops_the_workers_and_records_cancelled(self):
        root, wt = self.plan_repo(), self.worktree()
        path = self.running(root, wt)
        orca = DoneOrca()
        self.assertEqual(self.cancel(root, orca), 0, self.text())
        self.assertIn(["orchestration", "worker-stop", "--dispatch", "d_1"], [c[1:5] for c in orca.calls])
        with open(path) as fh:
            data = json.load(fh)
        self.assertEqual((data["phase"], data["audit_result"]), ("done", "cancelled"))
        self.assertEqual(data["tasks"]["T001"]["status"], "cancelled")
        self.assertIn("cancelled", self.text())

    def test_a_worker_cannot_cancel_the_run(self):
        root, wt = self.plan_repo(), self.worktree()
        path = self.running(root, wt)
        self.assertEqual(self.cancel(root, DoneOrca(), cwd=wt), 126, self.text())
        with open(path) as fh:
            self.assertEqual(json.load(fh)["phase"], "running")

    def test_a_live_driver_that_does_not_stop_is_named_and_nothing_changes(self):
        root, wt = self.plan_repo(), self.worktree()
        path = self.running(root, wt)
        lock, why = ship_state.driver_lock(root, CHANGE)
        self.addCleanup(lock.close)
        code = ship_done.run_cancel(root, CHANGE, OrcaClient(executable="ORCA", runner=DoneOrca()), say=self.say,
                                    env={}, cwd=root, stop_driver=lambda pid: None, wait=0)
        self.assertEqual(code, 1, self.text())
        self.assertIn("pid %d" % os.getpid(), self.text())
        with open(path) as fh:
            self.assertEqual(json.load(fh)["phase"], "running")

    def test_done_closes_a_cancelled_run_and_keeps_work_that_is_not_integrated(self):
        root, wt = self.plan_repo(), self.worktree()
        commit_file(wt, "x.txt", "x\n", "feat: half done")
        self.state(root, {"api": wt}, audit_result="cancelled")
        orca = DoneOrca(repos=[{"displayName": "api", "worktreeBaseRef": "origin/develop"}])
        code = ship_done.run_done(root, CHANGE, OrcaClient(executable="ORCA", runner=orca),
                                  driver_alive=lambda c: False, say=self.say, env={}, cwd=root)
        self.assertEqual(code, 0, self.text())
        self.assertEqual(orca.rm_paths(), [])
        self.assertTrue(os.path.isdir(wt))
        self.assertIn("kept worktree api", self.text())
        self.assertFalse(os.path.exists(ship_state.state_path(root, CHANGE)))


if __name__ == "__main__":
    unittest.main()
